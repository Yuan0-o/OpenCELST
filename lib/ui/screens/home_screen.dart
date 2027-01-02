import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/ai/assistant_chat_controller.dart';
import '../../core/ai/assistant_store.dart';
import '../../core/ai/background_paper_job_manager.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/history/exam_history_store.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/navigation/online_assessment_router.dart';
import '../../core/notifications/local_notification_service.dart';
import '../../core/papers/paper_repository.dart';
import '../../core/update/app_update_manager.dart';
import '../../core/update/external_url_opener.dart';
import '../../core/xfyun/background_grading_manager.dart';
import '../ios/desktop_sidebar_nav.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/desktop_layout_mode.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/ai_generation_progress_view.dart';
import '../widgets/ai_paper_ready_dialog.dart';
import '../widgets/app_update_dialog.dart';
import '../widgets/difficulty_spectrum_bar.dart';
import '../widgets/floating_glass_nav_bar.dart';
import '../widgets/tab_hero_card.dart';
import 'account_tab_view.dart';
import 'assistant_tab_view.dart';
import 'history_tab_view.dart';
import 'issue_screen.dart';
import 'placeholder_tab_views.dart';
import 'pro_membership_page.dart';
import 'section_training_tab_view.dart';
import 'settings_pages.dart';

enum HomeTab { home, history, assistant, account }

class ExamStartConfig {
  final String candidateNo;
  final String candidateName;
  final bool practiceMode;
  final bool strictExamMode;
  final double volume;
  final double recordVolume;
  final CelstPaper paper;
  final ExamSection section;

  const ExamStartConfig({
    required this.candidateNo,
    required this.candidateName,
    required this.practiceMode,
    this.strictExamMode = false,
    required this.volume,
    this.recordVolume = 0.85,
    required this.paper,
    this.section = ExamSection.full,
  });

  ExamStartConfig copyWith({
    double? volume,
    double? recordVolume,
    bool? strictExamMode,
    ExamSection? section,
  }) {
    return ExamStartConfig(
      candidateNo: candidateNo,
      candidateName: candidateName,
      practiceMode: practiceMode,
      strictExamMode: strictExamMode ?? this.strictExamMode,
      volume: volume ?? this.volume,
      recordVolume: recordVolume ?? this.recordVolume,
      paper: paper,
      section: section ?? this.section,
    );
  }
}

/// Minimalist Home & Paper Selection screen.
/// Desktop landscape: balanced widescreen two-column dashboard aligned to kDesktopMaxWidth.
/// Mobile portrait: clean vertical single-column flow with pinned bottom CTA.
class HomeScreen extends StatefulWidget {
  static const Key mobilePaperCardKey = Key('home-mobile-paper-card');
  static const Key difficultyDescriptionKey = Key('ai-difficulty-description');
  static const Key desktopLeftColumnKey = Key('home-desktop-left-column');
  static const Key desktopRightCardKey = Key('home-desktop-right-card');
  static const Key desktopSelectedOverviewCardKey =
      Key('home-desktop-selected-overview-card');

  final XfKeyPool keyPool;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final BackgroundPaperJobManager? backgroundJobManager;
  final AuthController? authController;
  final ExamHistoryStore? historyStore;
  final AppUpdateManager? updateManager;
  final AssistantStore? assistantStore;
  final AssistantChatController? assistantController;
  final AssistantConversation? initialAssistantConversation;
  final ValueChanged<AssistantConversation>? onAssistantConversationChanged;
  final ValueNotifier<String?>? notificationPayloadNotifier;
  final bool handleReadyPaperPrompt;
  final HomeTab initialTab;
  final bool openIssueOnStart;
  final String? initialIssueTicket;
  final ExamSection? initialSectionDetail;
  final ValueChanged<ExamSection?>? onTrackReturnSection;
  final ValueChanged<ExamStartConfig> onEnterSoundCheck;
  final ValueChanged<HomeTab>? onTrackReturnTab;
  final Future<bool> Function(ExamStartConfig cfg)? onEnterExamDirect;
  final Future<({String name, Uint8List bytes})?> Function()?
      pickZipFileOverride;

  const HomeScreen({
    super.key,
    required this.keyPool,
    required this.paperRepository,
    this.aiPaperService,
    this.backgroundJobManager,
    this.authController,
    this.historyStore,
    this.updateManager,
    this.assistantStore,
    this.assistantController,
    this.initialAssistantConversation,
    this.onAssistantConversationChanged,
    this.notificationPayloadNotifier,
    this.handleReadyPaperPrompt = true,
    this.initialTab = HomeTab.home,
    this.openIssueOnStart = false,
    this.initialIssueTicket,
    this.initialSectionDetail,
    this.onTrackReturnSection,
    required this.onEnterSoundCheck,
    this.onTrackReturnTab,
    this.onEnterExamDirect,
    this.pickZipFileOverride,
  });

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  static const List<FloatingNavItem> _navItems = [
    FloatingNavItem(
      label: '首页',
      icon: Icons.home_outlined,
      activeIcon: Icons.home_rounded,
    ),
    FloatingNavItem(
      label: '历史成绩',
      icon: Icons.bar_chart_outlined,
      activeIcon: Icons.bar_chart_rounded,
    ),
    FloatingNavItem(
      label: 'Aure',
      icon: Icons.auto_awesome_outlined,
      activeIcon: Icons.auto_awesome_rounded,
    ),
    FloatingNavItem(
      label: '账号',
      icon: Icons.person_outline_rounded,
      activeIcon: Icons.person_rounded,
    ),
  ];

  HomeTab _activeTab = HomeTab.home;
  bool _sidebarExpanded = false;
  bool _tabletPromptChecked = false;
  bool _returnToAssistantOnRootBack = false;
  int _historyActivationSeq = 0;
  int _assistantActivationSeq = 0;
  DateTime? _lastBackPressAt;
  final Map<ExamSection, List<OnlinePaperEntry>> _sectionAiEntries = {
    ExamSection.partA: <OnlinePaperEntry>[],
    ExamSection.partB: <OnlinePaperEntry>[],
    ExamSection.partC: <OnlinePaperEntry>[],
  };
  ExamHistoryStore? _localHistoryStore;
  int _lastOnlineReturnSeq = OnlineAssessmentRouter.instance.seq;
  final double _volume = 1.0;

  ExamHistoryStore get _effectiveHistoryStore =>
      widget.historyStore ??
      (_localHistoryStore ??= ExamHistoryStore(authController: widget.authController));
  static const Duration _kFailureNoticeDuration = Duration(seconds: 3);
  bool _loadingPaper = false;
  String? _loadingOnlineEntryId;
  bool _homeTopProgressScrolledOut = false;
  bool _generatingPaper = false;
  String? _statusMessage;
  Timer? _statusMessageTimer;
  int _statusMessageToken = 0;

  void _clearStatusMessageTimer() {
    _statusMessageTimer?.cancel();
    _statusMessageTimer = null;
  }

  void _setStatusMessage(
    String? message, {
    Duration? autoClearAfter,
  }) {
    _clearStatusMessageTimer();
    final token = ++_statusMessageToken;
    _statusMessage = message;
    if (message != null && autoClearAfter != null) {
      _statusMessageTimer = Timer(autoClearAfter, () {
        _statusMessageTimer = null;
        if (!mounted || _statusMessageToken != token) return;
        setState(() => _statusMessage = null);
      });
    }
  }

  void _showFailureNotice({
    required String statusMessage,
    String? toastMessage,
    VoidCallback? extraState,
  }) {
    if (!mounted) return;
    final p = CelstColors.of(context);
    setState(() {
      extraState?.call();
      _setStatusMessage(
        statusMessage,
        autoClearAfter: _kFailureNoticeDuration,
      );
    });
    CelstToast.show(
      context,
      toastMessage ?? statusMessage,
      icon: Icons.error_outline_rounded,
      accentColor: p.red,
      duration: _kFailureNoticeDuration,
    );
  }
  AiGenerationProgress? _aiProgress;
  AiGenerationCancelToken? _aiCancelToken;
  int _aiGenerationSeq = 0;

  CelstPaper? _selectedPaper;
  final Map<String, CelstPaper> _localPaperCache = {};
  final Set<String> _sessionGeneratedAiPaperIds = {};
  static const int _kDefaultOnlineFeedCards = 16;

  List<OnlinePaperEntry> _onlinePapers = const [];
  List<OnlinePaperEntry> _onlineFeedPapers = const [];
  int _feedOffset = 0;
  bool _refreshingFeed = false;
  double _feedRefreshTurns = 0.0;
  Timer? _feedMinSpinTimer;
  Completer<void>? _feedMinSpinCompleter;
  int _visibleFeedCount = _kDefaultOnlineFeedCards;
  int _lastFeedAutoRetrySessionGen = -1;
  OnlinePaperEntry? _selectedOnline;
  String _selectedYear = 'all'; // 'all' | '2026' | '2025' | ...
  bool _userPickedPaper = false;

  String get _onlineBankApiBase =>
      (widget.authController?.apiBaseUrl ??
              widget.aiPaperService?.config.apiBaseUrl ??
              '')
          .trim();

  UserAccount? get _currentUser => widget.authController?.user;
  bool get _enforcePro => _currentUser != null;
  bool get _isPro => _currentUser?.isProActive == true;
  bool get _canGenerateAiPaper =>
      !_enforcePro ||
      _isPro ||
      (_currentUser!.canGenerateAiPaper && _sessionGeneratedAiPaperIds.isEmpty);

  bool _isPaperLocked(OnlinePaperEntry entry) {
    if (!_enforcePro || _isPro) return false;
    if (_sessionGeneratedAiPaperIds.contains(entry.id)) return false;
    return !_currentUser!.canAccessPaperId(entry.id);
  }

  void _onAuthChanged() {
    if (!mounted) return;
    final gen = widget.authController?.sessionGeneration ?? -1;
    if (_onlineFeedPapers.isEmpty &&
        !_refreshingFeed &&
        _onlineBankApiBase.isNotEmpty &&
        gen != _lastFeedAutoRetrySessionGen) {
      _lastFeedAutoRetrySessionGen = gen;
      unawaited(_loadOnlineScrapedFeed());
    }
    setState(() {});
  }

  void _onOnlineAssessmentReturn() {
    final evt = OnlineAssessmentRouter.instance.lastEvent;
    if (evt == null || evt.seq == _lastOnlineReturnSeq || !mounted) return;
    _lastOnlineReturnSeq = evt.seq;
    if (evt.target == OnlineAssessmentTarget.issue &&
        widget.authController != null) {
      setState(() => _activeTab = HomeTab.account);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || widget.authController == null) return;
        Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => IssueScreen(
              authController: widget.authController!,
              initialTicket: evt.ticket,
            ),
          ),
        );
      });
      return;
    }
    setState(() => _activeTab = HomeTab.home);
  }

  bool _openingProPage = false;

  Future<void> _promptUpgrade([String? reason]) async {
    final auth = widget.authController;
    if (auth == null || !mounted || _openingProPage) return;
    _openingProPage = true;
    try {
      await openProMembershipPage(
        context,
        auth,
        reasonMessage: reason,
      );
    } finally {
      _openingProPage = false;
    }
  }

  Widget? _buildFreeQuotaChip() {
    if (!_enforcePro || _isPro) return null;
    final q = _currentUser!.quota;
    final limit = q.dailyExamLimit ?? 2;
    final rem = q.dailyExamRemaining ?? limit;
    final p = CelstColors.of(context);
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () => _promptUpgrade(),
      child: CelstPillBadge(
        label: '今日剩余 $rem/$limit 次',
        color: rem > 0 ? p.orangeText : p.redText,
        backgroundColor: rem > 0 ? p.orangeBg : p.redBg,
        borderColor: rem > 0 ? p.orangeBorder : p.redBorder,
        borderWidth: 0.6,
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        fontWeight: FontWeight.w600,
      ),
    );
  }

  final ScrollController _desktopListCtrl = ScrollController();
  late final List<ScrollController> _tabScrollCtrls = List.generate(
    HomeTab.values.length,
    (_) => ScrollController(),
  );

  bool _isRealPaper(OnlinePaperEntry e) =>
      e.isRealExam ||
      e.category == 'real' ||
      e.id.startsWith('gaokao-') ||
      RegExp(r'^20\d{2}-[A-Z]$').hasMatch(e.id);

  List<int> get _availableYears {
    final years = <int>{};
    for (final e in _onlinePapers) {
      if (e.year != null && e.year! > 2000) years.add(e.year!);
    }
    final list = years.toList()..sort((a, b) => b.compareTo(a));
    return list;
  }

  List<OnlinePaperEntry> get _filteredOnlinePapers {
    if (_selectedYear == 'all') return _onlinePapers;
    final y = int.tryParse(_selectedYear);
    if (y == null) return _onlinePapers;
    return _onlinePapers.where((e) => e.year == y).toList();
  }

  String _badgeLabelFor(OnlinePaperEntry e) {
    if (e.url.startsWith('local://')) return '本地';
    if (e.year != null) return '${e.year}';
    if (_isRealPaper(e)) return '真题';
    return 'AI';
  }

  String _displayTitleFor(OnlinePaperEntry e) {
    final topic = e.topic?.trim() ?? '';
    return topic.isNotEmpty ? '${e.title} · $topic' : e.title;
  }

  Widget _buildFilterChips({
    bool compact = false,
    double horizontalPadding = IosSpacing.s16,
  }) {
    final items = <CelstChipItem>[
      CelstChipItem(id: 'all', label: '全部 (${_onlinePapers.length})'),
      ..._availableYears.map((y) => CelstChipItem(id: '$y', label: '$y')),
    ];
    return CelstChipStrip(
      items: items,
      selectedId: _selectedYear,
      horizontalPadding: horizontalPadding,
      compact: compact,
      onSelected: (key) => setState(() => _selectedYear = key),
    );
  }

  void _onBackgroundPaperReady(CelstPaper paper, String section, String jobId) {
    if (!mounted) return;
    _sessionGeneratedAiPaperIds.add(paper.id);
    unawaited(widget.authController?.refreshMe());
    _localPaperCache[paper.id] = paper;
    if (section == 'part_a' || section == 'part_b' || section == 'part_c') {
      final entry = OnlinePaperEntry(
        id: paper.id,
        title: paper.title,
        url: 'local://${paper.id}',
        sourceType: 'ai_local',
        sourceLabel: 'AI 模拟卷',
        hasPartAVideo: paper.partA.videoSource != null,
        createdAt: DateTime.now().toIso8601String(),
      );
      final targetSec = parseExamSectionKey(section);
      setState(() {
        if (_statusMessage == '已转入后台生成') {
          _setStatusMessage(null);
        }
        _sectionAiEntries[targetSec] = [
          entry,
          ...(_sectionAiEntries[targetSec] ?? const [])
              .where((e) => e.id != entry.id),
        ];
      });
    } else {
      _addAndSelectLocalPaper(
        paper,
        status: _statusMessage == '已转入后台生成' ? null : _statusMessage,
      );
    }
    unawaited(_loadOnlineScrapedFeed());
  }

  void _onNotificationPayloadChanged() {
    final notifier = widget.notificationPayloadNotifier;
    final raw = notifier?.value;
    if (raw == null || raw.trim().isEmpty || !mounted) return;
    notifier!.value = null;
    unawaited(_handleNotificationTapPayload(raw));
  }

  Future<void> _handleNotificationTapPayload(String raw) async {
    try {
      final obj = jsonDecode(raw);
      if (obj is! Map) return;
      if (obj['type']?.toString() != 'paper_ready') return;
      final jobId = obj['jobId']?.toString() ?? '';
      final paperId = obj['paperId']?.toString() ?? '';
      final section = parseExamSectionKey(obj['section']?.toString() ?? 'full');
      widget.backgroundJobManager?.markPromptHandled(
        jobId: jobId,
        paperId: paperId,
      );
      CelstPaper? paper = _localPaperCache[paperId] ??
          widget.backgroundJobManager?.getDownloadedPaper(
            jobId: jobId,
            paperId: paperId,
          );
      if (paper == null && jobId.isNotEmpty) {
        final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
        paper = await svc.downloadFinishedJobPaper(jobId, paperId: paperId);
      }
      if (paper == null || !mounted) return;
      final resolved = paper;
      widget.backgroundJobManager?.markPromptHandled(
        jobId: jobId,
        paperId: resolved.id,
      );
      _sessionGeneratedAiPaperIds.add(resolved.id);
      _localPaperCache[resolved.id] = resolved;
      if (section.isSectionTraining) {
        if (_enforcePro && !_isPro && !_currentUser!.hasDailyExamRemaining) {
          await _promptUpgrade(
            '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次练习。',
          );
          return;
        }
        unlockAudioOnUserGesture();
        final user = widget.authController?.user;
        final cfg = ExamStartConfig(
          candidateNo: user?.userId ?? '202700010088',
          candidateName: user?.username ?? '考生',
          practiceMode: true,
          strictExamMode: false,
          volume: _volume,
          recordVolume: 0.85,
          paper: resolved,
          section: section,
        );
        if (widget.onEnterExamDirect != null) {
          await widget.onEnterExamDirect!(cfg);
        } else {
          widget.onEnterSoundCheck(cfg);
        }
        return;
      }
      setState(() {
        _activeTab = HomeTab.home;
        _selectedPaper = resolved;
        _setStatusMessage(null);
      });
      if (_enforcePro && !_isPro && !_currentUser!.hasDailyExamRemaining) {
        await _promptUpgrade(
          '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次模考。',
        );
        return;
      }
      final strictMode = await _askExamModeDialog();
      if (strictMode == null || !mounted) return;
      unlockAudioOnUserGesture();
      final user = widget.authController?.user;
      widget.onEnterSoundCheck(
        ExamStartConfig(
          candidateNo: user?.userId ?? '202700010088',
          candidateName: user?.username ?? '考生',
          practiceMode: !strictMode,
          strictExamMode: strictMode,
          volume: _volume,
          recordVolume: 0.85,
          paper: resolved,
          section: ExamSection.full,
        ),
      );
    } catch (_) {
      if (mounted) {
        _showFailureNotice(statusMessage: 'AI 生成卷加载失败，请稍后重试');
      }
    }
  }

  @override
  void initState() {
    super.initState();
    _activeTab = widget.initialTab;
    if (_activeTab == HomeTab.history) {
      _historyActivationSeq = 1;
    } else if (_activeTab == HomeTab.assistant) {
      _assistantActivationSeq = 1;
    }
    _tabScrollCtrls[HomeTab.home.index].addListener(_onHomeScrollChanged);
    _desktopListCtrl.addListener(_onHomeScrollChanged);
    DesktopLayoutPreference.shared.addListener(_onDesktopLayoutModeChanged);
    widget.authController?.addListener(_onAuthChanged);
    widget.backgroundJobManager?.onPaperReady = _onBackgroundPaperReady;
    widget.notificationPayloadNotifier?.addListener(_onNotificationPayloadChanged);
    OnlineAssessmentRouter.instance.addListener(_onOnlineAssessmentReturn);
    if (widget.notificationPayloadNotifier?.value != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _onNotificationPayloadChanged();
      });
    }
    unawaited(
      (widget.aiPaperService ?? AiPaperService(widget.keyPool))
          .cancelOrphanedJobIfAny(),
    );
    final completed = widget.backgroundJobManager?.completedPapers;
    if (completed != null && completed.isNotEmpty) {
      for (final item in completed.reversed) {
        final cp = item.paper;
        _sessionGeneratedAiPaperIds.add(cp.id);
        _localPaperCache[cp.id] = cp;
        final entry = OnlinePaperEntry(
          id: cp.id,
          title: cp.title,
          url: 'local://${cp.id}',
          sourceType: 'ai_local',
          sourceLabel: 'AI 模拟卷',
          hasPartAVideo: cp.partA.videoSource != null,
          createdAt: DateTime.now().toIso8601String(),
        );
        if (item.section == 'part_a' ||
            item.section == 'part_b' ||
            item.section == 'part_c') {
          final targetSec = parseExamSectionKey(item.section);
          _sectionAiEntries[targetSec] = [
            entry,
            ...(_sectionAiEntries[targetSec] ?? const [])
                .where((e) => e.id != entry.id),
          ];
        } else {
          _onlinePapers = [
            entry,
            ..._onlinePapers.where((e) => e.id != entry.id),
          ];
          _selectedPaper = cp;
          _selectedOnline = entry;
          _selectedYear = 'all';
          _userPickedPaper = true;
        }
      }
    }
    _loadOnlinePapers();
    unawaited(_loadOnlineScrapedFeed());
    if (widget.openIssueOnStart && widget.authController != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || widget.authController == null) return;
        Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => IssueScreen(
              authController: widget.authController!,
              initialTicket: widget.initialIssueTicket,
            ),
          ),
        );
      });
    } else if (widget.initialSectionDetail != null &&
        widget.initialSectionDetail!.isSectionTraining) {
      final sec = widget.initialSectionDetail!;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        _openSectionTrainingDetail(sec, returnTab: _activeTab);
      });
    }
  }

  @override
  void didUpdateWidget(covariant HomeScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.authController != widget.authController) {
      oldWidget.authController?.removeListener(_onAuthChanged);
      widget.authController?.addListener(_onAuthChanged);
    }
    if (oldWidget.notificationPayloadNotifier != widget.notificationPayloadNotifier) {
      oldWidget.notificationPayloadNotifier?.removeListener(_onNotificationPayloadChanged);
      widget.notificationPayloadNotifier?.addListener(_onNotificationPayloadChanged);
    }
    if (oldWidget.backgroundJobManager != widget.backgroundJobManager) {
      widget.backgroundJobManager?.onPaperReady = _onBackgroundPaperReady;
    }
  }

  @override
  void dispose() {
    widget.notificationPayloadNotifier?.removeListener(_onNotificationPayloadChanged);
    if (widget.backgroundJobManager?.onPaperReady == _onBackgroundPaperReady) {
      widget.backgroundJobManager?.onPaperReady = null;
    }
    OnlineAssessmentRouter.instance.removeListener(_onOnlineAssessmentReturn);
    _tabScrollCtrls[HomeTab.home.index].removeListener(_onHomeScrollChanged);
    _desktopListCtrl.removeListener(_onHomeScrollChanged);
    DesktopLayoutPreference.shared.removeListener(_onDesktopLayoutModeChanged);
    widget.authController?.removeListener(_onAuthChanged);
    _localHistoryStore?.dispose();
    _aiCancelToken?.cancel();
    _aiCancelToken = null;
    _cancelFeedMinSpin();
    _clearStatusMessageTimer();
    _desktopListCtrl.dispose();
    for (final ctrl in _tabScrollCtrls) {
      ctrl.dispose();
    }
    super.dispose();
  }

  Future<void> _loadOnlinePapers() async {
    final items = await widget.paperRepository.fetchOnlineCatalog();
    if (!mounted) return;
    OnlinePaperEntry? autoSelect;
    setState(() {
      final localEntries = _onlinePapers
          .where((e) => e.url.startsWith('local://'))
          .toList();
      final localIds = localEntries.map((e) => e.id).toSet();
      _onlinePapers = [
        ...localEntries,
        ...items.where((e) => !localIds.contains(e.id)),
      ];
      if (!_userPickedPaper &&
          _selectedOnline == null &&
          _onlinePapers.isNotEmpty) {
        final firstUnlocked = _onlinePapers.where((e) => !_isPaperLocked(e));
        autoSelect = firstUnlocked.isNotEmpty
            ? firstUnlocked.first
            : _onlinePapers.first;
      }
    });
    if (autoSelect != null) {
      await _selectOnlinePaper(autoSelect!, fromUser: false);
    }
  }

  Future<void> _startFeedMinSpin(Duration duration) {
    _cancelFeedMinSpin();
    final completer = Completer<void>();
    _feedMinSpinCompleter = completer;
    _feedMinSpinTimer = Timer(duration, () {
      if (!completer.isCompleted) completer.complete();
    });
    return completer.future;
  }

  void _cancelFeedMinSpin() {
    _feedMinSpinTimer?.cancel();
    _feedMinSpinTimer = null;
    final c = _feedMinSpinCompleter;
    _feedMinSpinCompleter = null;
    if (c != null && !c.isCompleted) {
      c.complete();
    }
  }

  Future<void> _loadOnlineScrapedFeed({
    bool forceRemote = false,
    bool fromUserTap = false,
  }) async {
    if (_refreshingFeed) return;
    final apiBase = _onlineBankApiBase;
    Future<void>? minSpinFuture;
    if (fromUserTap) {
      final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
      triggerIosHaptic(selection: true);
      setState(() {
        _refreshingFeed = true;
        _feedRefreshTurns += 1.0;
        _visibleFeedCount = _kDefaultOnlineFeedCards;
      });
      if (!disableAnim) {
        minSpinFuture = _startFeedMinSpin(const Duration(milliseconds: 520));
      }
    } else {
      if (apiBase.isEmpty) return;
      _refreshingFeed = true;
    }
    if (apiBase.isEmpty) {
      if (minSpinFuture != null) await minSpinFuture;
      if (mounted) {
        setState(() {
          if (fromUserTap &&
              _onlineFeedPapers.length > _kDefaultOnlineFeedCards) {
            _feedOffset = (_feedOffset + _kDefaultOnlineFeedCards) %
                _onlineFeedPapers.length;
          }
          _refreshingFeed = false;
        });
      } else {
        _refreshingFeed = false;
      }
      return;
    }
    try {
      final bank = await widget.paperRepository.fetchOnlineBank(
        apiBase,
        kind: 'full',
        limit: 48,
      );
      if (bank.isNotEmpty) {
        if (minSpinFuture != null) await minSpinFuture;
        if (!mounted) return;
        setState(() {
          _onlineFeedPapers = bank;
          _feedOffset = fromUserTap ? 0 : (_feedOffset % bank.length);
          _visibleFeedCount = _kDefaultOnlineFeedCards.clamp(1, bank.length);
        });
        return;
      }
      final feed = await widget.paperRepository.fetchOnlineScrapedFeed(apiBase);
      if (minSpinFuture != null) await minSpinFuture;
      if (!mounted) return;
      if (feed.isNotEmpty) {
        final next = feed.take(48).toList();
        setState(() {
          _onlineFeedPapers = next;
          _feedOffset = fromUserTap ? 0 : (_feedOffset % next.length);
          _visibleFeedCount = _kDefaultOnlineFeedCards.clamp(1, next.length);
        });
      } else if (fromUserTap &&
          _onlineFeedPapers.length > _kDefaultOnlineFeedCards) {
        setState(() {
          _feedOffset = (_feedOffset + _kDefaultOnlineFeedCards) %
              _onlineFeedPapers.length;
        });
      }
    } catch (_) {
      if (minSpinFuture != null) await minSpinFuture;
      if (mounted &&
          fromUserTap &&
          _onlineFeedPapers.length > _kDefaultOnlineFeedCards) {
        setState(() {
          _feedOffset = (_feedOffset + _kDefaultOnlineFeedCards) %
              _onlineFeedPapers.length;
        });
      }
    } finally {
      if (mounted) {
        setState(() => _refreshingFeed = false);
      } else {
        _refreshingFeed = false;
      }
    }
  }

  String _formatDotDate(String? raw) {
    final m = RegExp(r'^(\d{4})-(\d{2})-(\d{2})').firstMatch((raw ?? '').trim());
    if (m != null) return '${m.group(1)}.${m.group(2)}.${m.group(3)}';
    final now = DateTime.now();
    return '${now.year}.${now.month.toString().padLeft(2, '0')}.${now.day.toString().padLeft(2, '0')}';
  }

  Future<String?> _askCustomZipName(String defaultName) async {
    final ctrl = TextEditingController(text: defaultName);
    final result = await showDialog<String>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('命名导入试卷', style: IosText.headline(color: p.label)),
          content: TextField(
            controller: ctrl,
            autofocus: true,
            maxLength: 60,
            style: IosText.subheadline(color: p.label),
            decoration: celstGlassInputDecoration(
              p,
              labelText: '试卷名称（可重复）',
              counterText: '',
            ),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(),
            ),
            CelstAlertAction(
              label: const Text('确定导入'),
              isDefault: true,
              onPressed: () {
                final trimmed = ctrl.text.trim();
                Navigator.of(ctx).pop(
                  trimmed.isEmpty ? defaultName : trimmed,
                );
              },
            ),
          ],
        );
      },
    );
    ctrl.dispose();
    return result;
  }

  Future<bool?> _askExamModeDialog() {
    return showExamModeChoiceDialog(context);
  }

  Future<void> _startOnlineFeedPaper(OnlinePaperEntry entry) async {
    if (_loadingPaper) return;
    if (_enforcePro && !_isPro && !_currentUser!.hasDailyExamRemaining) {
      await _promptUpgrade(
        '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次模考。',
      );
      return;
    }
    final strictMode = await _askExamModeDialog();
    if (strictMode == null || !mounted) return;
    unlockAudioOnUserGesture();
    setState(() {
      _loadingPaper = true;
      _loadingOnlineEntryId = entry.id;
    });
    try {
      final cached = _localPaperCache[entry.id];
      final rawPaper =
          cached ?? await widget.paperRepository.downloadOnlinePaper(entry);
      final tagged = rawPaper.copyWith(
        sourceType: entry.category == 'online_bank' ? 'online_bank' : 'online_feed',
        sourceLabel: entry.sourceLabel ?? '在线题库',
      );
      _localPaperCache[entry.id] = tagged;
      if (!mounted) return;
      setState(() {
        _selectedPaper = tagged;
        _selectedOnline = entry;
        _loadingPaper = false;
        _loadingOnlineEntryId = null;
      });
      widget.onTrackReturnTab?.call(HomeTab.home);
      final user = widget.authController?.user;
      widget.onEnterSoundCheck(
        ExamStartConfig(
          candidateNo: user?.userId ?? '202700010088',
          candidateName: user?.username ?? '考生',
          practiceMode: !strictMode,
          strictExamMode: strictMode,
          volume: _volume,
          recordVolume: 0.85,
          paper: tagged,
        ),
      );
    } catch (e) {
      if (!mounted) return;
      _showFailureNotice(
        statusMessage: '加载在线试卷失败',
        toastMessage: '加载在线试卷失败，请稍后重试',
        extraState: () {
          _loadingPaper = false;
          _loadingOnlineEntryId = null;
        },
      );
    }
  }

  Widget _buildBackgroundGradingBanner() {
    return AnimatedBuilder(
      animation: BackgroundGradingManager.shared,
      builder: (context, _) {
        final jobs = BackgroundGradingManager.shared.visibleJobs;
        if (jobs.isEmpty) return const SizedBox.shrink();
        final p = CelstColors.of(context);
        return Padding(
          padding: const EdgeInsets.only(bottom: IosSpacing.s12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final j in jobs)
                Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: GestureDetector(
                    onTap: j.status == GradingQueueStatus.succeeded &&
                            j.completedRecord != null
                        ? () {
                            BackgroundGradingManager.shared.onGradingReady
                                ?.call(j);
                          }
                        : null,
                    child: GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(IosRadius.md),
                      backdrop: false,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 10,
                      ),
                      child: Row(
                        children: [
                          if (j.isWaitingOrActive)
                            const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          else
                            Icon(
                              j.status == GradingQueueStatus.succeeded
                                  ? Icons.check_circle_rounded
                                  : Icons.error_outline_rounded,
                              size: 18,
                              color: j.status == GradingQueueStatus.succeeded
                                  ? p.green
                                  : p.red,
                            ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              '${j.paperTitle} · ${j.displayLabel}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.footnote(color: p.label).copyWith(
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                          if (j.status == GradingQueueStatus.failed)
                            IconButton(
                              icon: Icon(
                                Icons.close_rounded,
                                size: 16,
                                color: p.secondaryLabel,
                              ),
                              onPressed: () => unawaited(
                                BackgroundGradingManager.shared
                                    .acknowledge(j.ticketId),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildBackgroundJobsBanner() {
    final mgr = widget.backgroundJobManager;
    if (mgr == null) return const SizedBox.shrink();
    return AnimatedBuilder(
      animation: mgr,
      builder: (ctx, _) {
        final jobs = mgr.activeJobs;
        if (jobs.isEmpty) return const SizedBox.shrink();
        final p = CelstColors.of(ctx);
        return Padding(
          padding: const EdgeInsets.only(bottom: IosSpacing.s16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final job in jobs.take(2)) ...[
                GlassSurface(
                  material: GlassMaterial.regular,
                  shape: CelstShape.squircle(
                    IosRadius.lg,
                    side: BorderSide(
                      color: p.accent.withValues(alpha: 0.35),
                      width: 0.8,
                    ),
                  ),
                  backdrop: false,
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
                  child: Row(
                    children: [
                      SizedBox(
                        width: 24,
                        height: 24,
                        child: CircularProgressIndicator(
                          value: (job.progress / 100.0).clamp(0.08, 1.0),
                          strokeWidth: 2.6,
                          strokeCap: StrokeCap.round,
                          backgroundColor: p.fill,
                          color: p.accent,
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              job.isQueued
                                  ? (job.aheadCount > 0
                                      ? '排队中 · 前方 ${job.aheadCount} 人'
                                      : '排队中 · 即将开始')
                                  : '后台生成中 · ${job.progress}%',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.subheadline(color: p.label).copyWith(
                                fontWeight: FontWeight.w600,
                                height: 1.25,
                                fontFeatures: IosText.tabular,
                              ),
                            ),
                            if (job.message.isNotEmpty) ...[
                              const SizedBox(height: IosSpacing.s4),
                              Text(
                                job.message,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.caption2(color: p.secondaryLabel)
                                    .copyWith(height: 1.35),
                              ),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(width: 8),
                      GlassButton(
                        variant: GlassButtonVariant.plain,
                        onPressed: () => unawaited(mgr.cancelJob(job.jobId)),
                        child: Text('取消', style: IosText.footnote(color: p.red)),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 8),
              ],
            ],
          ),
        );
      },
    );
  }

  Widget _buildOnlineFeedSection({required bool desktop}) {
    if (_onlineFeedPapers.isEmpty &&
        !_refreshingFeed &&
        _onlineBankApiBase.isEmpty) {
      return const SizedBox.shrink();
    }
    final p = CelstColors.of(context);
    final disableAnim = MediaQuery.disableAnimationsOf(context);
    final total = _onlineFeedPapers.length;
    final rotated = <OnlinePaperEntry>[];
    for (var i = 0; i < total; i++) {
      rotated.add(_onlineFeedPapers[(_feedOffset + i) % total]);
    }
    final shown = rotated.take(_visibleFeedCount).toList();
    final cols = desktop ? 4 : 2;
    final cardH = desktop ? 118.0 : 112.0;
    final rows = <Widget>[];
    for (var i = 0; i < shown.length; i += cols) {
      final slice = shown.skip(i).take(cols).toList();
      rows.add(
        Padding(
          padding: const EdgeInsets.only(bottom: IosSpacing.s12),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var c = 0; c < cols; c++) ...[
                if (c > 0) const SizedBox(width: IosSpacing.s12),
                Expanded(
                  child: c < slice.length
                      ? _buildFeedCard(p, slice[c], height: cardH)
                      : const SizedBox.shrink(),
                ),
              ],
            ],
          ),
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: IosSpacing.s24),
        Row(
          children: [
            Container(
              width: 3,
              height: 16,
              decoration: BoxDecoration(
                color: p.teal,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                '在线题库',
                style: IosText.headline(color: p.label),
              ),
            ),
            CelstRefreshPillButton(
              buttonKey: const Key('online-feed-refresh-button'),
              spinnerKey: const Key('online-feed-refresh-spinner'),
              progressRingKey: const Key('online-feed-refresh-ring'),
              label: '换一批',
              loading: _refreshingFeed,
              turns: _feedRefreshTurns,
              onTap: () => unawaited(
                _loadOnlineScrapedFeed(
                  forceRemote: true,
                  fromUserTap: true,
                ),
              ),
              onSpinEnd: () {
                if (_refreshingFeed && mounted) {
                  setState(() => _feedRefreshTurns += 1.0);
                }
              },
            ),
          ],
        ),
        const SizedBox(height: IosSpacing.s12),
        if (_onlineFeedPapers.isNotEmpty)
          AnimatedOpacity(
            opacity: _refreshingFeed ? 0.56 : 1.0,
            duration: disableAnim
                ? Duration.zero
                : const Duration(milliseconds: 180),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: rows,
            ),
          )
        else if (_refreshingFeed)
          GlassSurface(
            material: GlassMaterial.regular,
            shape: CelstShape.squircle(
              IosRadius.md,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            backdrop: false,
            sheen: false,
            elevated: false,
            padding: const EdgeInsets.symmetric(vertical: IosSpacing.s24),
            child: const Center(child: CircularProgressIndicator()),
          )
        else
          GlassSurface(
            material: GlassMaterial.regular,
            shape: CelstShape.squircle(
              IosRadius.md,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            backdrop: false,
            sheen: false,
            elevated: false,
            padding: const EdgeInsets.all(IosSpacing.s16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  '在线题库暂未加载',
                  style: IosText.subheadline(color: p.secondaryLabel),
                ),
                const SizedBox(height: IosSpacing.s12),
                GlassButton(
                  key: const Key('online-feed-retry-button'),
                  variant: GlassButtonVariant.glass,
                  size: GlassButtonSize.medium,
                  onPressed: () => unawaited(
                    _loadOnlineScrapedFeed(
                      forceRemote: true,
                      fromUserTap: true,
                    ),
                  ),
                  child: const Text('重新加载'),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildFeedCard(
    CelstPalette p,
    OnlinePaperEntry entry, {
    double height = 112.0,
  }) {
    final rawBadge = (entry.sourceLabel ?? '在线题库').trim();
    final badge = rawBadge.toLowerCase() == 'gradient_fallback'
        ? 'AI 模拟卷'
        : (rawBadge.isEmpty ? '在线题库' : rawBadge);
    return GestureDetector(
      onTap: _loadingPaper ? null : () => _startOnlineFeedPaper(entry),
      child: SizedBox(
        height: height,
        child: GlassSurface(
          backdrop: false,
          shape: CelstShape.squircle(
            IosRadius.md,
            side: BorderSide(color: p.borderSubtle, width: 0.6),
          ),
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Row(
                children: [
                  Flexible(
                    child: CelstPillBadge(
                      label: badge,
                      color: p.accentDark,
                      backgroundColor: p.accentSoft,
                    ),
                  ),
                  const SizedBox(width: 6),
                  if (_loadingOnlineEntryId == entry.id)
                    SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: p.accent,
                      ),
                    )
                  else
                    Icon(
                      Icons.play_circle_outline_rounded,
                      size: 18,
                      color: p.accent,
                    ),
                ],
              ),
              Text(
                entry.title,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: IosText.subheadline(color: p.label)
                    .copyWith(fontWeight: FontWeight.w600, height: 1.28),
              ),
              Text(
                '制作于${_formatDotDate(entry.createdAt)}',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: IosText.caption2(color: p.secondaryLabel).copyWith(
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _addAndSelectLocalPaper(CelstPaper paper, {String? status}) {
    final isAi = paper.id.startsWith('celst-ai-');
    final entry = OnlinePaperEntry(
      id: paper.id,
      title: paper.title,
      url: 'local://${paper.id}',
      sourceType: isAi ? 'ai_local' : null,
      sourceLabel: isAi ? 'AI 模拟卷' : null,
      hasPartAVideo: paper.partA.videoSource != null,
      createdAt: isAi ? DateTime.now().toIso8601String() : null,
    );
    _localPaperCache[paper.id] = paper;
    _userPickedPaper = true;
    setState(() {
      _onlinePapers = [
        entry,
        ..._onlinePapers.where((e) => e.id != entry.id),
      ];
      _selectedPaper = paper;
      _selectedOnline = entry;
      _selectedYear = 'all';
      _setStatusMessage(status);
    });
  }

  Future<void> _showImportErrorDialog(String reason) async {
    if (!mounted) return;
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Row(
            mainAxisSize: MainAxisSize.min,
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(Icons.error_outline_rounded, color: p.red, size: 20),
              const SizedBox(width: 6),
              Text('导入失败', style: IosText.headline(color: p.label)),
            ],
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                reason,
                textAlign: TextAlign.center,
                style: IosText.footnote(color: p.label).copyWith(height: 1.5),
              ),
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: CelstShape.squircleDecoration(
                  radius: IosRadius.xs,
                  color: p.tertiaryFill,
                ),
                child: Text(
                  '请确认压缩包按 OpenCELST 格式打包：根目录需包含 manifest.json 以及 media/（或兼容旧版 audio/）下的完整媒体文件。',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel)
                      .copyWith(height: 1.45),
                ),
              ),
            ],
          ),
          actions: [
            CelstAlertAction(
              label: const Text('我知道了'),
              isDefault: true,
              onPressed: () => Navigator.pop(ctx),
            ),
          ],
        );
      },
    );
  }

  Future<void> _importZipPaper() async {
    if (_enforcePro && !_isPro) {
      await _promptUpgrade('导入本地 .zip 试卷为 Premium 会员专属权益，非 Premium 仅可使用 2026 年 A/B 真题与 1 套 AI 生成模拟卷。');
      return;
    }
    try {
      String fileName;
      Uint8List bytes;
      if (widget.pickZipFileOverride != null) {
        final picked = await widget.pickZipFileOverride!();
        if (picked == null) return;
        fileName = picked.name;
        bytes = picked.bytes;
      } else {
        final file = await FilePicker.pickFile(
          type: FileType.custom,
          allowedExtensions: ['zip'],
        );
        if (file == null) return;
        fileName = file.name;
        bytes = await file.readAsBytes();
      }
      final rawPaper = PaperRepository.importFromZipBytes(
        bytes,
        fileName: fileName,
      );
      await GlyphGuard.ensurePaper(rawPaper);
      if (!mounted) return;
      final customName = await _askCustomZipName(rawPaper.title);
      if (customName == null || !mounted) return;
      final uniqueId = 'custom-${DateTime.now().millisecondsSinceEpoch}';
      final paper = rawPaper.copyWith(
        id: uniqueId,
        title: customName,
        sourceType: 'custom_zip',
        sourceLabel: '自定义导入',
      );
      await GlyphGuard.ensurePaper(paper);
      if (!mounted) return;
      _addAndSelectLocalPaper(paper, status: '已导入试卷：${paper.title}');
    } on FormatException catch (e) {
      if (!mounted) return;
      _showFailureNotice(statusMessage: '导入失败：${e.message}');
      await _showImportErrorDialog(e.message);
    } catch (_) {
      if (!mounted) return;
      const msg = '文件无法解析，请确认其为按 OpenCELST 格式包装的 .zip 试卷包';
      _showFailureNotice(statusMessage: '导入失败：$msg');
      await _showImportErrorDialog(msg);
    }
  }

  Future<void> _selectOnlinePaper(
    OnlinePaperEntry entry, {
    bool fromUser = true,
  }) async {
    if (fromUser && _isPaperLocked(entry)) {
      await _promptUpgrade(
        '非 Premium 账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成模拟卷，升级 Premium 解锁全部 48 套历年真题。',
      );
      return;
    }
    if (fromUser) _userPickedPaper = true;
    final cached = _localPaperCache[entry.id];
    if (cached != null) {
      setState(() {
        _selectedPaper = cached;
        _selectedOnline = entry;
        _setStatusMessage(null);
      });
      return;
    }
    final prevOnline = _selectedOnline;
    setState(() {
      _loadingPaper = true;
      _selectedOnline = entry;
      _setStatusMessage(fromUser ? '正在加载试卷...' : null);
    });
    try {
      final paper = await widget.paperRepository.downloadOnlinePaper(entry);
      if (!mounted) return;
      _localPaperCache[entry.id] = paper;
      setState(() {
        _selectedPaper = paper;
        _setStatusMessage(null);
      });
    } catch (_) {
      if (!mounted) return;
      if (fromUser) {
        _showFailureNotice(
          statusMessage: '加载失败，请稍后重试',
          extraState: () => _selectedOnline = prevOnline,
        );
      } else {
        setState(() => _selectedOnline = prevOnline);
      }
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
  }

  Future<void> _openPaperPickerSheet() async {
    final candidates = _filteredOnlinePapers;
    if (candidates.isEmpty || _loadingPaper) return;
    triggerIosHaptic(selection: true);
    final picked = await showCelstSheet<OnlinePaperEntry>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => _PaperPickerSheet(
        papers: candidates,
        selectedPaperId: _selectedOnline?.id,
        initialYearKey: _selectedYear,
        isLocked: _isPaperLocked,
      ),
    );
    if (picked != null && mounted) {
      await _selectOnlinePaper(picked);
    }
  }

  Future<void> _openAiGenerateDialog() async {
    if (widget.backgroundJobManager?.hasActiveJob == true) {
      CelstToast.show(context, '当前账号已有正在生成的试卷，请等待完成后再试');
      return;
    }
    if (!_canGenerateAiPaper) {
      await _promptUpgrade('非 Premium 账号仅支持 1 次 AI 生成模拟卷，升级 OpenCELST Premium 即可无限次 AI 生卷。');
      return;
    }
    final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
    var selectedDifficulty = ExamDifficulty.standard;
    Timer? elapsedTimer;
    AiGenerationCancelToken? activeToken;
    var elapsedSec = 0;
    bool continuedInBackground = false;
    bool markedDialogOpen = false;
    CelstPaper? completedPaper;
    var completedJobId = '';
    String? proRequiredMessage;

    void cancelActiveGeneration({bool clearState = true}) {
      elapsedTimer?.cancel();
      elapsedTimer = null;
      final token = activeToken;
      activeToken = null;
      if (token != null) {
        final jid = token.backendJobId ?? '';
        token.cancel();
        if (identical(_aiCancelToken, token)) {
          _aiCancelToken = null;
        }
        if (completedPaper == null && jid.isNotEmpty) {
          widget.backgroundJobManager?.untrackCancelledJob(jid);
        }
      }
      if (clearState && mounted && (_generatingPaper || _aiProgress != null)) {
        setState(() {
          _generatingPaper = false;
          _aiProgress = null;
        });
      }
    }

    try {
      await showDialog<void>(
        context: context,
        barrierDismissible: true,
        builder: (ctx) => StatefulBuilder(
          builder: (ctx, setDlg) {
            final p = CelstColors.of(ctx);
            final currentProgress = _aiProgress;
            final descStyle =
                IosText.caption1(color: p.textBody).copyWith(height: 1.45);
            final scaledLineHeight =
                MediaQuery.textScalerOf(ctx).scale(descStyle.fontSize!) *
                    (descStyle.height ?? 1.45);
            final descBoxHeight = (scaledLineHeight * 2).ceilToDouble() + 18.0;

            return PopScope<Object?>(
              canPop: !_generatingPaper,
              child: CelstAlertDialog(
                maxWidth: 390,
                material: GlassMaterial.modal,
                scrollable: false,
                title: Text('AI 生成模拟卷', style: IosText.headline(color: p.label)),
                content: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (!_generatingPaper) ...[
                      DifficultySpectrumBar(
                        value: selectedDifficulty,
                        enabled: !_generatingPaper,
                        onChanged: (d) {
                          if (ctx.mounted) {
                            setDlg(() => selectedDifficulty = d);
                          }
                        },
                      ),
                      const SizedBox(height: IosSpacing.s12),
                      Container(
                        height: descBoxHeight,
                        alignment: Alignment.centerLeft,
                        padding: const EdgeInsets.symmetric(
                          horizontal: IosSpacing.s12,
                          vertical: IosSpacing.s8,
                        ),
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.sm,
                          color: p.tertiaryFill,
                        ),
                        child: Text(
                          selectedDifficulty.description,
                          key: HomeScreen.difficultyDescriptionKey,
                          textAlign: TextAlign.left,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: descStyle,
                        ),
                      ),
                      const SizedBox(height: IosSpacing.s12),
                      Text(
                        '系统将随机抓取视频与主题自动命制试卷',
                        textAlign: TextAlign.center,
                        style: IosText.caption1(color: p.secondaryLabel),
                      ),
                    ],
                    if (_generatingPaper || currentProgress != null) ...[
                      if (!_generatingPaper) const SizedBox(height: 14),
                      AiGenerationProgressView(
                        progress: currentProgress ??
                            AiGenerationProgress.initial(
                              engineLabel: svc.config.hasBackendServer
                                  ? '云端实时进度'
                                  : 'AI 出卷',
                            ),
                        elapsedSecOverride:
                            _generatingPaper ? elapsedSec : null,
                        onBackgroundContinue: (_generatingPaper &&
                                svc.config.hasBackendServer &&
                                widget.backgroundJobManager != null)
                            ? () {
                                continuedInBackground = true;
                                if (markedDialogOpen) {
                                  markedDialogOpen = false;
                                  widget.backgroundJobManager
                                      ?.endForegroundGenerationDialog();
                                }
                                elapsedTimer?.cancel();
                                elapsedTimer = null;
                                final tok = activeToken;
                                activeToken = null;
                                if (tok != null) {
                                  tok.detach();
                                  if (identical(_aiCancelToken, tok)) {
                                    _aiCancelToken = null;
                                  }
                                }
                                if (mounted) {
                                  setState(() {
                                    _generatingPaper = false;
                                    _aiProgress = null;
                                    _setStatusMessage('已转入后台生成');
                                  });
                                }
                                widget.backgroundJobManager!
                                    .markBackgroundContinued();
                                unawaited(widget.authController?.refreshMe());
                                if (ctx.mounted) Navigator.pop(ctx);
                                CelstToast.show(context, '已转入后台生成，完成后将自动通知并可进入考试');
                              }
                            : null,
                      ),
                    ],
                  ],
                ),
                actions: [
                  CelstAlertAction(
                    label: const Text('取消'),
                    onPressed: () {
                      cancelActiveGeneration(clearState: true);
                      if (ctx.mounted) Navigator.pop(ctx);
                    },
                  ),
                  CelstAlertAction(
                    label: Text(
                      _generatingPaper
                          ? '生成中...'
                          : (currentProgress?.failed == true
                              ? '重新生成'
                              : '立即生成'),
                    ),
                    isDefault: true,
                    onPressed: _generatingPaper
                        ? null
                        : () async {
                            unawaited(requestLocalNotificationPermission());
                            final token = AiGenerationCancelToken();
                            token.onBackendJobId((jid) {
                              widget.backgroundJobManager?.trackStartedJob(
                                jobId: jid,
                                section: 'full',
                                difficulty: selectedDifficulty.code,
                              );
                            });
                            final seq = ++_aiGenerationSeq;
                            activeToken = token;
                            _aiCancelToken = token;
                            if (!markedDialogOpen) {
                              markedDialogOpen = true;
                              widget.backgroundJobManager
                                  ?.beginForegroundGenerationDialog();
                            }
                            final startedAt = DateTime.now();
                            elapsedSec = 0;
                            elapsedTimer?.cancel();
                            elapsedTimer = Timer.periodic(
                              const Duration(seconds: 1),
                              (_) {
                                if (token.isCancelled ||
                                    _aiGenerationSeq != seq ||
                                    !mounted) {
                                  return;
                                }
                                elapsedSec = DateTime.now()
                                    .difference(startedAt)
                                    .inSeconds;
                                if (ctx.mounted) setDlg(() {});
                              },
                            );
                            setState(() {
                              _generatingPaper = true;
                              _aiProgress = AiGenerationProgress.initial(
                                engineLabel: svc.config.hasBackendServer
                                    ? '云端实时进度'
                                    : 'AI 出卷',
                              );
                            });
                            if (ctx.mounted) setDlg(() {});
                            try {
                              final paper = await svc.generatePaper(
                                difficulty: selectedDifficulty,
                                cancelToken: token,
                                onProgress: (prog) {
                                  if (token.isCancelled ||
                                      _aiGenerationSeq != seq ||
                                      !mounted) {
                                    return;
                                  }
                                  setState(() => _aiProgress = prog);
                                  if (ctx.mounted) setDlg(() {});
                                },
                              );
                              if (token.isCancelled ||
                                  _aiGenerationSeq != seq ||
                                  !mounted) {
                                return;
                              }
                              _sessionGeneratedAiPaperIds.add(paper.id);
                              completedPaper = paper;
                              completedJobId = token.backendJobId ?? '';
                              elapsedTimer?.cancel();
                              elapsedTimer = null;
                              if (identical(activeToken, token)) {
                                activeToken = null;
                              }
                              if (identical(_aiCancelToken, token)) {
                                _aiCancelToken = null;
                              }
                              setState(() {
                                _generatingPaper = false;
                                _aiProgress = null;
                              });
                              _addAndSelectLocalPaper(paper);
                              unawaited(widget.authController?.refreshMe());
                              if (ctx.mounted) Navigator.pop(ctx);
                            } on AiGenerationCancelledException {
                              return;
                            } on ActivePaperJobExistsException catch (e) {
                              if (mounted) {
                                setState(() {
                                  _generatingPaper = false;
                                  _aiProgress = null;
                                });
                              }
                              unawaited(widget.backgroundJobManager?.syncNow());
                              if (ctx.mounted) Navigator.pop(ctx);
                              if (mounted) CelstToast.show(context, e.message);
                              return;
                            } on AiProRequiredException catch (e) {
                              if (token.isCancelled ||
                                  _aiGenerationSeq != seq ||
                                  !mounted) {
                                return;
                              }
                              final failedJid = token.backendJobId ?? '';
                              if (failedJid.isNotEmpty) {
                                widget.backgroundJobManager
                                    ?.untrackCancelledJob(failedJid);
                              }
                              final isSparkDenied =
                                  e.code == 'builtin_spark_access_denied';
                              if (!isSparkDenied) {
                                proRequiredMessage = e.message;
                              }
                              unawaited(widget.authController?.refreshMe());
                              setState(() {
                                _generatingPaper = false;
                                _aiProgress = null;
                              });
                              if (ctx.mounted) Navigator.pop(ctx);
                              if (isSparkDenied && mounted) {
                                CelstToast.show(context, e.message);
                              }
                            } catch (e) {
                              if (token.isCancelled ||
                                  _aiGenerationSeq != seq ||
                                  !mounted) {
                                return;
                              }
                              final failedJid = token.backendJobId ?? '';
                              if (failedJid.isNotEmpty) {
                                widget.backgroundJobManager
                                    ?.untrackCancelledJob(failedJid);
                              }
                              elapsedSec = DateTime.now()
                                  .difference(startedAt)
                                  .inSeconds;
                              final prev = _aiProgress;
                              final errMsg = prev?.errorMessage ??
                                  e.toString().replaceFirst(
                                        RegExp(r'^Bad state:\s*'),
                                        '',
                                      );
                              _showFailureNotice(
                                statusMessage: '生成失败：$errMsg',
                                extraState: () {
                                  _generatingPaper = false;
                                  _aiProgress = (prev ??
                                          AiGenerationProgress.initial(
                                            engineLabel:
                                                svc.config.hasBackendServer
                                                    ? '云端实时进度'
                                                    : 'AI 出卷',
                                          ))
                                      .copyWith(
                                    failed: true,
                                    stageLabel: '生成失败',
                                    errorMessage: errMsg,
                                    elapsedSec: elapsedSec,
                                  );
                                },
                              );
                              if (ctx.mounted) setDlg(() {});
                            } finally {
                              if (identical(activeToken, token)) {
                                elapsedTimer?.cancel();
                                elapsedTimer = null;
                                activeToken = null;
                              }
                              if (identical(_aiCancelToken, token)) {
                                _aiCancelToken = null;
                              }
                            }
                          },
                  ),
                ],
              ),
            );
          },
        ),
      );
    } finally {
      if (!continuedInBackground) {
        cancelActiveGeneration(clearState: true);
      }
      final finished = completedPaper;
      if (finished != null && mounted) {
        widget.backgroundJobManager?.recordCompletedPaper(
          paper: finished,
          section: 'full',
          jobId: completedJobId,
          sendSystemNotification: true,
        );
        if (widget.handleReadyPaperPrompt) {
          widget.backgroundJobManager?.markPromptHandled(
            jobId: completedJobId,
            paperId: finished.id,
          );
        }
      }
      if (markedDialogOpen) {
        markedDialogOpen = false;
        widget.backgroundJobManager?.endForegroundGenerationDialog();
      }
    }
    if (proRequiredMessage != null && mounted) {
      await _promptUpgrade(proRequiredMessage);
      return;
    }
    final finishedPaper = completedPaper;
    if (finishedPaper != null && mounted && widget.handleReadyPaperPrompt) {
      final enter = await showAiPaperReadyDialog(
        context,
        paper: finishedPaper,
        section: ExamSection.full,
      );
      if (enter == true && mounted) {
        await _enterSoundCheck();
      }
    }
  }

  Future<void> _enterSoundCheck() async {
    final paper = _selectedPaper;
    if (paper == null) return;
    if (_enforcePro && !_isPro) {
      final allowedPaper =
          _sessionGeneratedAiPaperIds.contains(paper.id) ||
              _currentUser!.canAccessPaperId(paper.id);
      if (!allowedPaper) {
        unawaited(
          _promptUpgrade(
            '非 Premium 账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成模拟卷，升级 Premium 解锁全部 48 套历年真题。',
          ),
        );
        return;
      }
      if (!_currentUser!.hasDailyExamRemaining) {
        unawaited(
          _promptUpgrade(
            '非 Premium 账号每天最多进行 2 次模考，今日次数已用完，升级 Premium 享无限次模考。',
          ),
        );
        return;
      }
    }
    final strictMode = await _askExamModeDialog();
    if (strictMode == null || !mounted) return;
    unlockAudioOnUserGesture();
    widget.onTrackReturnTab?.call(HomeTab.home);
    final user = widget.authController?.user;
    widget.onEnterSoundCheck(
      ExamStartConfig(
        candidateNo: user?.userId ?? '202700010088',
        candidateName: user?.username ?? '考生',
        practiceMode: !strictMode,
        strictExamMode: strictMode,
        volume: _volume,
        recordVolume: 0.85,
        paper: paper,
      ),
    );
  }

  void _onHomeScrollChanged() {
    if (!mounted) return;
    final ctrl = _tabScrollCtrls[HomeTab.home.index];
    final off = ctrl.hasClients ? ctrl.offset : 0.0;
    final hidden = off > 140.0;
    if (hidden != _homeTopProgressScrolledOut) {
      setState(() => _homeTopProgressScrolledOut = hidden);
    }
  }

  Future<void> _redoHistoryEntry(ExamHistoryEntry entry) async {
    if (_loadingPaper) return;
    setState(() => _loadingPaper = true);
    try {
      CelstPaper? paper = _localPaperCache[entry.paperId];
      if (paper == null) {
        OnlinePaperEntry? match;
        for (final p in _onlinePapers) {
          if (p.id == entry.paperId) {
            match = p;
            break;
          }
        }
        if (match != null) {
          paper = await widget.paperRepository.downloadOnlinePaper(match);
        } else {
          final builtins = await widget.paperRepository.loadBundledCatalog();
          for (final b in builtins) {
            if (b.id == entry.paperId) {
              paper = await widget.paperRepository.downloadOnlinePaper(b);
              break;
            }
          }
        }
      }
      if (!mounted) return;
      if (paper == null) {
        _showFailureNotice(
          statusMessage: '未找到对应试卷',
          toastMessage: '未找到该历史记录对应的试卷，无法重做',
          extraState: () => _loadingPaper = false,
        );
        return;
      }
      _localPaperCache[paper.id] = paper;
      setState(() => _loadingPaper = false);
      widget.onTrackReturnTab?.call(HomeTab.history);
      final user = widget.authController?.user;
      widget.onEnterSoundCheck(
        ExamStartConfig(
          candidateNo: user?.userId ?? '202700010088',
          candidateName: user?.username ?? '考生',
          practiceMode: true,
          strictExamMode: false,
          volume: _volume,
          recordVolume: 0.85,
          paper: paper,
          section: entry.section,
        ),
      );
    } catch (_) {
      if (!mounted) return;
      _showFailureNotice(
        statusMessage: '加载试卷失败',
        toastMessage: '加载试卷失败，请稍后重试',
        extraState: () => _loadingPaper = false,
      );
    }
  }

  void _onDesktopLayoutModeChanged() {
    if (!mounted) return;
    setState(() {});
  }

  void _switchTab(HomeTab next) {
    if (!mounted) return;
    setState(() {
      _activeTab = next;
      if (next == HomeTab.history) {
        _historyActivationSeq++;
      } else if (next == HomeTab.assistant) {
        _assistantActivationSeq++;
      }
    });
  }

  void _openSectionTrainingDetail(
    ExamSection section, {
    HomeTab returnTab = HomeTab.home,
  }) {
    final target =
        section.isSectionTraining ? section : ExamSection.partA;
    widget.onTrackReturnTab?.call(returnTab);
    widget.onTrackReturnSection?.call(target);
    var enteringExam = false;
    Navigator.of(context)
        .push(
      MaterialPageRoute<void>(
        builder: (_) => SectionTrainingDetailPage(
          section: target,
          catalogPapers: _onlinePapers
              .where(
                (e) =>
                    e.category != 'online_bank' && e.category != 'online_feed',
              )
              .toList(),
          sectionAiEntries: _sectionAiEntries[target] ?? const [],
          paperCache: _localPaperCache,
          sessionGeneratedAiPaperIds: _sessionGeneratedAiPaperIds,
          paperRepository: widget.paperRepository,
          aiPaperService: widget.aiPaperService,
          backgroundJobManager: widget.backgroundJobManager,
          handleReadyPaperPrompt: widget.handleReadyPaperPrompt,
          keyPool: widget.keyPool,
          authController: widget.authController,
          isPaperLocked: _isPaperLocked,
          onStartTrainingAsync: widget.onEnterExamDirect != null
              ? (paper, sec) async {
                  final user = widget.authController?.user;
                  final ok = await widget.onEnterExamDirect!(
                    ExamStartConfig(
                      candidateNo: user?.userId ?? '202700010088',
                      candidateName: user?.username ?? '考生',
                      practiceMode: true,
                      volume: _volume,
                      recordVolume: 0.85,
                      paper: paper,
                      section: sec,
                    ),
                  );
                  if (ok) enteringExam = true;
                  return ok;
                }
              : null,
          onStartTraining: (paper, sec) {
            enteringExam = true;
            final user = widget.authController?.user;
            widget.onEnterSoundCheck(
              ExamStartConfig(
                candidateNo: user?.userId ?? '202700010088',
                candidateName: user?.username ?? '考生',
                practiceMode: true,
                volume: _volume,
                recordVolume: 0.85,
                paper: paper,
                section: sec,
              ),
            );
          },
          onAiEntryAdded: (entry) {
            if (!mounted) return;
            setState(() {
              _sectionAiEntries[target] = [
                entry,
                ...(_sectionAiEntries[target] ?? const [])
                    .where((e) => e.id != entry.id),
              ];
            });
          },
        ),
      ),
    ).whenComplete(() {
      if (!enteringExam) {
        widget.onTrackReturnSection?.call(null);
      }
    });
  }

  void _handleAssistantNavigate(String target) {
    if (!mounted) return;
    switch (target) {
      case 'home':
        _returnToAssistantOnRootBack = true;
        _switchTab(HomeTab.home);
        break;
      case 'training':
        unawaited(() async {
          final chosen = await showSectionTrainingPickerSheet(context);
          if (chosen != null && mounted) {
            _openSectionTrainingDetail(chosen, returnTab: HomeTab.assistant);
          }
        }());
        break;
      case 'training_part_a':
        _openSectionTrainingDetail(ExamSection.partA, returnTab: HomeTab.assistant);
        break;
      case 'training_part_b':
        _openSectionTrainingDetail(ExamSection.partB, returnTab: HomeTab.assistant);
        break;
      case 'training_part_c':
        _openSectionTrainingDetail(ExamSection.partC, returnTab: HomeTab.assistant);
        break;
      case 'history':
        _returnToAssistantOnRootBack = true;
        _switchTab(HomeTab.history);
        break;
      case 'account':
        _returnToAssistantOnRootBack = true;
        _switchTab(HomeTab.account);
        break;
      case 'settings':
        if (widget.authController != null) {
          Navigator.of(context).push(
            MaterialPageRoute<void>(
              builder: (_) => SettingsPage(
                authController: widget.authController!,
                historyStore: _effectiveHistoryStore,
                updateManager: widget.updateManager,
                onDeleteAccount: () =>
                    openDeleteAccountFlow(context, widget.authController!),
              ),
            ),
          );
        }
        break;
    }
  }

  void _handleRootBackPressed() {
    if (_returnToAssistantOnRootBack && _activeTab != HomeTab.assistant) {
      _returnToAssistantOnRootBack = false;
      _switchTab(HomeTab.assistant);
      return;
    }
    if (_activeTab != HomeTab.home) {
      _switchTab(HomeTab.home);
      return;
    }
    if (kIsWeb) return;
    final now = DateTime.now();
    if (_lastBackPressAt != null &&
        now.difference(_lastBackPressAt!) <=
            const Duration(milliseconds: 2500)) {
      CelstToast.hideCurrent();
      SystemNavigator.pop();
      return;
    }
    _lastBackPressAt = now;
    CelstToast.show(context, '再按一次退出应用', duration: const Duration(seconds: 2));
  }

  bool _resolveDesktopMode(BuildContext context) {
    final pref = DesktopLayoutPreference.shared.mode;
    if (DesktopLayoutPreference.isAndroidPlatform) {
      if (pref == DesktopLayoutMode.desktop) return true;
      if (pref == DesktopLayoutMode.mobile) return false;
      if (!_tabletPromptChecked &&
          !DesktopLayoutPreference.shared.tabletPromptShown &&
          MediaQuery.sizeOf(context).shortestSide >= 600) {
        _tabletPromptChecked = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted) return;
          unawaited(_promptAndroidTabletMode());
        });
      }
    }
    return isDesktopLandscape(context);
  }

  Future<void> _promptAndroidTabletMode() async {
    await DesktopLayoutPreference.shared.markTabletPromptShown();
    if (!mounted) return;
    final chooseDesktop = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('检测到平板设备', style: IosText.headline(color: p.label)),
          content: Text(
            '是否进入电脑显示模式？',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('暂不进入'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('进入电脑模式'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (chooseDesktop == true && mounted) {
      await DesktopLayoutPreference.shared.setMode(DesktopLayoutMode.desktop);
      setState(() {});
    }
  }

  @override
  Widget build(BuildContext context) {
    final desktop = _resolveDesktopMode(context);
    final navStack = Stack(
      children: [
        Positioned.fill(
          child: SafeArea(
            top: false,
            bottom: false,
            child: IndexedStack(
              index: _activeTab.index,
              children: [
                desktop ? _buildDesktopBody() : _buildMobileBody(),
                HistoryTabView(
                  historyStore: _effectiveHistoryStore,
                  scrollController: _tabScrollCtrls[HomeTab.history.index],
                  isActive: _activeTab == HomeTab.history,
                  activationSeq: _historyActivationSeq,
                  onGoHome: () => _switchTab(HomeTab.home),
                  onTrainSection: (sec) {
                    _openSectionTrainingDetail(
                      sec,
                      returnTab: HomeTab.history,
                    );
                  },
                  onRedoEntry: (entry) => unawaited(_redoHistoryEntry(entry)),
                ),
                AssistantTabView(
                  authController: widget.authController,
                  historyStore: _effectiveHistoryStore,
                  store: widget.assistantStore,
                  controller: widget.assistantController,
                  initialConversation: widget.initialAssistantConversation,
                  onConversationChanged: widget.onAssistantConversationChanged,
                  onNavigate: _handleAssistantNavigate,
                  isActive: _activeTab == HomeTab.assistant,
                  activationSeq: _assistantActivationSeq,
                ),
                (widget.authController != null &&
                        widget.authController!.user != null)
                    ? AccountTabView(
                        authController: widget.authController!,
                        scrollController:
                            _tabScrollCtrls[HomeTab.account.index],
                        historyStore: _effectiveHistoryStore,
                        updateManager: widget.updateManager,
                        onGoHome: () => _switchTab(HomeTab.home),
                      )
                    : AccountPlaceholderView(
                        scrollController:
                            _tabScrollCtrls[HomeTab.account.index],
                      ),
              ],
            ),
          ),
        ),
        if (!kIsWeb && widget.updateManager != null)
          Positioned(
            left: 0,
            right: 0,
            bottom: (desktop ? 20 : 92) + MediaQuery.paddingOf(context).bottom,
            child: AppUpdateFloatingBanner(
              manager: widget.updateManager!,
              onTap: () {
                showAppUpdateDialog(
                  context,
                  manager: widget.updateManager!,
                  onOpenExternalUrl: (url) async {
                    final ok = await openExternalUrl(url);
                    if (!ok && mounted) {
                      await Clipboard.setData(ClipboardData(text: url));
                      if (mounted) {
                        CelstToast.show(context, '已复制链接，请在浏览器中打开：$url');
                      }
                    }
                  },
                  onCopyUrl: (url) async {
                    await Clipboard.setData(ClipboardData(text: url));
                    if (mounted) {
                      CelstToast.show(context, '已复制下载链接');
                    }
                  },
                );
              },
            ),
          ),
        if (_loadingPaper &&
            _activeTab == HomeTab.home &&
            _homeTopProgressScrolledOut)
          Positioned.fill(
            key: const Key('home-scrolled-loading-overlay'),
            child: ColoredBox(
              color: Colors.black.withValues(alpha: 0.24),
              child: const Center(
                child: GlassSurface(
                  material: GlassMaterial.regular,
                  padding: EdgeInsets.all(20),
                  child: SizedBox(
                    width: 28,
                    height: 28,
                    child: CircularProgressIndicator(strokeWidth: 3),
                  ),
                ),
              ),
            ),
          ),
        if (!desktop)
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: FloatingGlassNavBar(
              selectedIndex: _activeTab.index,
              items: _navItems,
              onSelected: (index) {
                _returnToAssistantOnRootBack = false;
                _switchTab(HomeTab.values[index]);
              },
            ),
          ),
      ],
    );

    return PopScope(
      canPop: kIsWeb && _activeTab == HomeTab.home && !_returnToAssistantOnRootBack,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _handleRootBackPressed();
      },
      child: AnnotatedRegion<SystemUiOverlayStyle>(
        value: celstSystemUiOverlayStyle(Theme.of(context).brightness),
        child: Scaffold(
          body: desktop
              ? Row(
                  children: [
                    DesktopSidebarNav(
                      items: _navItems,
                      currentIndex: _activeTab.index,
                      expanded: _sidebarExpanded,
                      onToggleExpanded: () =>
                          setState(() => _sidebarExpanded = !_sidebarExpanded),
                      onTap: (index) {
                        _returnToAssistantOnRootBack = false;
                        _switchTab(HomeTab.values[index]);
                      },
                    ),
                    Expanded(child: navStack),
                  ],
                )
              : navStack,
        ),
      ),
    );
  }

  Widget _buildHomeHeroCard({required bool desktop, Widget? trailing}) {
    final p = CelstColors.of(context);
    return CelstTabHeroCard(
      leading: CelstTabHeroBadge.logo(
        child: Image.asset(
          'assets/brand/logo.png',
          width: 56,
          height: 56,
          fit: BoxFit.contain,
          errorBuilder: (_, __, ___) => Icon(
            Icons.home_rounded,
            size: 36,
            color: p.accent,
          ),
        ),
      ),
      title: 'OpenCELST',
      subtitle: '广东省普通高考英语听说模拟',
      trailing: trailing,
    );
  }

  Widget _buildDesktopBody() {
    final p = CelstColors.of(context);
    final listHeight =
        (MediaQuery.sizeOf(context).height - 460.0).clamp(246.0, 300.0);

    return ScrollConfiguration(
      behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
      child: NotificationListener<ScrollNotification>(
        onNotification: (_) => false,
        child: SingleChildScrollView(
      physics: const TopClampingBouncingScrollPhysics(),
      controller: _tabScrollCtrls[0],
      padding: celstTabScrollPadding(context),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _buildHomeHeroCard(desktop: true),
              const SizedBox(height: IosSpacing.s16),
              _buildBackgroundJobsBanner(),
              _buildBackgroundGradingBanner(),
              IntrinsicHeight(
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Expanded(
                      flex: 5,
                      child: KeyedSubtree(
                        key: HomeScreen.desktopLeftColumnKey,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            _buildDesktopStructureCard(p),
                            const SizedBox(height: IosSpacing.s16),
                            Expanded(
                              child: _buildDesktopSelectedOverviewCard(p),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(width: IosSpacing.s24),
                    Expanded(
                      flex: 7,
                      child: KeyedSubtree(
                        key: HomeScreen.desktopRightCardKey,
                        child: GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(
                        IosRadius.lg,
                        side: BorderSide(color: p.borderSubtle, width: 0.7),
                      ),
                      backdrop: false,
                      sheen: false,
                      elevated: false,
                      padding: const EdgeInsets.symmetric(
                        vertical: IosSpacing.s24,
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Padding(
                            padding: const EdgeInsets.symmetric(
                              horizontal: IosSpacing.s24,
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                Wrap(
                                  alignment: WrapAlignment.spaceBetween,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  spacing: IosSpacing.s8,
                                  runSpacing: IosSpacing.s8,
                                  children: [
                                    Text(
                                      '试卷选择',
                                      style: IosText.headline(color: p.label),
                                    ),
                                    Wrap(
                                      spacing: 10,
                                      runSpacing: IosSpacing.s8,
                                      crossAxisAlignment:
                                          WrapCrossAlignment.center,
                                      children: [
                                        PressableScale(
                                          enabled: !_loadingPaper &&
                                              !_generatingPaper,
                                          child: OutlinedButton.icon(
                                            onPressed: (_loadingPaper ||
                                                    _generatingPaper)
                                                ? null
                                                : _importZipPaper,
                                            icon: const Icon(
                                              Icons.folder_open_rounded,
                                              size: 17,
                                            ),
                                            label: Text(
                                              '导入本地试卷',
                                              style: IosText.footnote(
                                                color: p.accent,
                                              ).copyWith(
                                                fontWeight: FontWeight.w600,
                                              ),
                                            ),
                                          ),
                                        ),
                                        PressableScale(
                                          enabled: !_generatingPaper &&
                                              !_loadingPaper,
                                          child: OutlinedButton.icon(
                                            onPressed: (_generatingPaper ||
                                                    _loadingPaper)
                                                ? null
                                                : _openAiGenerateDialog,
                                            icon: const Icon(
                                              Icons.auto_awesome_rounded,
                                              size: 17,
                                            ),
                                              label: Text(
                                                'AI 生成新卷',
                                                style: IosText.footnote(
                                                  color: p.accent,
                                                ).copyWith(
                                                  fontWeight: FontWeight.w600,
                                                ),
                                              ),
                                            ),
                                          ),
                                          SizedBox(
                                            height: IosSpacing.s44,
                                            child: PressableScale(
                                              enabled: _selectedPaper != null &&
                                                  !_loadingPaper,
                                              child: ElevatedButton.icon(
                                                onPressed: (_selectedPaper ==
                                                            null ||
                                                        _loadingPaper)
                                                    ? null
                                                    : _enterSoundCheck,
                                                icon: const Icon(
                                                  Icons.mic_none_rounded,
                                                  size: 19,
                                                ),
                                                label: CelstOpticalText(
                                                  '进入考试',
                                                  style: IosText.subheadline(
                                                    color: Colors.white,
                                                  ).copyWith(
                                                    fontWeight: FontWeight.w600,
                                                  ),
                                                ),
                                              ),
                                            ),
                                          ),
                                      ],
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 14),
                                Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 14,
                                    vertical: IosSpacing.s12,
                                  ),
                                  decoration: CelstShape.squircleDecoration(
                                    radius: IosRadius.sm,
                                    color: p.accentSoft,
                                    side: BorderSide(
                                      color: p.accentBorder,
                                      width: 0.6,
                                    ),
                                  ),
                                  child: Row(
                                    children: [
                                      Icon(
                                        Icons.check_circle_rounded,
                                        size: 18,
                                        color: p.accent,
                                      ),
                                      const SizedBox(width: 10),
                                      Expanded(
                                        child: Text(
                                          '当前已选：${_selectedPaper?.title ?? _selectedOnline?.title ?? '正在加载内置真题...'}',
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: IosText.subheadline(
                                            color: p.accentDark,
                                          ).copyWith(
                                            fontWeight: FontWeight.w600,
                                          ),
                                        ),
                                      ),
                                      if (_buildFreeQuotaChip()
                                          case final chip?) ...[
                                        const SizedBox(width: IosSpacing.s8),
                                        chip,
                                      ],
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: IosSpacing.s8),
                          _buildFilterChips(
                            compact: false,
                            horizontalPadding: IosSpacing.s24,
                          ),
                          const SizedBox(height: IosSpacing.s8),
                          Padding(
                            padding: const EdgeInsets.symmetric(
                              horizontal: IosSpacing.s24,
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                if (_loadingPaper)
                                  Padding(
                                    padding: const EdgeInsets.only(bottom: 10),
                                    child: LinearProgressIndicator(
                                      color: p.accent,
                                    ),
                                  ),
                                Builder(
                                  builder: (_) {
                                    final entries = _filteredOnlinePapers;
                                    if (entries.isEmpty) {
                                      return SizedBox(
                                        height: listHeight,
                                        child: Center(
                                          child: Text(
                                            '正在加载真题题库...',
                                            style: IosText.footnote(
                                              color: p.secondaryLabel,
                                            ),
                                          ),
                                        ),
                                      );
                                    }
                                    return Container(
                                      height: listHeight,
                                      clipBehavior: Clip.antiAlias,
                                      decoration: CelstShape.squircleDecoration(
                                        radius: IosRadius.md,
                                        color: p.secondaryFill,
                                        side: BorderSide(
                                          color: p.borderSubtle,
                                          width: 0.5,
                                        ),
                                      ),
                                      child: Scrollbar(
                                        controller: _desktopListCtrl,
                                        thumbVisibility: true,
                                        child: ListView.separated(
                                          physics: const BouncingScrollPhysics(),
                                          controller: _desktopListCtrl,
                                          itemCount: entries.length,
                                          separatorBuilder: (_, __) => Padding(
                                            padding: const EdgeInsets.only(
                                              left: 44,
                                            ),
                                            child: Divider(
                                              height: 0.5,
                                              thickness: 0.5,
                                              color: p.separator,
                                            ),
                                          ),
                                          itemBuilder: (_, i) {
                                            final entry = entries[i];
                                            final isLocal =
                                                entry.url.startsWith('local://');
                                            final isReal = _isRealPaper(entry);
                                            final selected =
                                                _selectedOnline?.id == entry.id;
                                            return _buildPaperRow(
                                              title: entry.title,
                                              subtitle: entry.topic,
                                              badge: _badgeLabelFor(entry),
                                              isReal: isReal,
                                              selected: selected,
                                              locked: _isPaperLocked(entry),
                                              icon: isLocal
                                                  ? Icons.auto_awesome_outlined
                                                  : (isReal
                                                      ? Icons.menu_book_outlined
                                                      : Icons.cloud_outlined),
                                              onTap: _loadingPaper
                                                  ? null
                                                  : () =>
                                                      _selectOnlinePaper(entry),
                                            );
                                          },
                                        ),
                                      ),
                                    );
                                  },
                                ),
                                if (_statusMessage != null) ...[
                                  const SizedBox(height: IosSpacing.s12),
                                  Text(
                                    _statusMessage!,
                                    style: IosText.caption1(color: p.accentDark)
                                        .copyWith(fontWeight: FontWeight.w600),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                    ),
                  ),
                ],
                ),
              ),
              SectionTrainingEmbeddedSection(
                catalogPapers: _onlinePapers
                    .where(
                      (e) =>
                          e.category != 'online_bank' &&
                          e.category != 'online_feed',
                    )
                    .toList(),
                sectionAiEntries: _sectionAiEntries,
                onOpenSection: _openSectionTrainingDetail,
                desktop: true,
              ),
              _buildOnlineFeedSection(desktop: true),
            ],
          ),
        ),
      ),
      ),
      ),
    );
  }

  Widget _buildDesktopStructureCard(CelstPalette p) {
    final items = <(String, String, String, Color, Color)>[
      ('Part A', '模仿朗读', '20分', p.greenText, p.greenBg),
      (
        'Part B',
        '角色扮演',
        '16分',
        p.indigo,
        p.indigo.withValues(alpha: p.isDark ? 0.22 : 0.12),
      ),
      ('Part C', '故事复述', '24分', p.orangeText, p.orangeBg),
    ];
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.7),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '考试结构',
                  style: IosText.headline(color: p.label),
                ),
              ),
              CelstPillBadge(
                label: '全程约 20 分钟',
                color: p.secondaryLabel,
                backgroundColor: p.tertiaryFill,
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                fontSize: 11,
                fontWeight: FontWeight.w600,
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s12),
          Row(
            children: [
              Expanded(
                flex: 20,
                child: Container(
                  height: 6,
                  decoration: BoxDecoration(
                    color: p.green,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                  ),
                ),
              ),
              const SizedBox(width: IosSpacing.s4),
              Expanded(
                flex: 16,
                child: Container(
                  height: 6,
                  decoration: BoxDecoration(
                    color: p.indigo,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                  ),
                ),
              ),
              const SizedBox(width: IosSpacing.s4),
              Expanded(
                flex: 24,
                child: Container(
                  height: 6,
                  decoration: BoxDecoration(
                    color: p.orange,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s8),
          ...List.generate(items.length, (i) {
            final (code, name, score, badgeFg, badgeBg) = items[i];
            return Column(
              children: [
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  child: Row(
                    children: [
                      CelstPillBadge(
                        label: code,
                        color: badgeFg,
                        backgroundColor: badgeBg,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 9,
                          vertical: 4,
                        ),
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Text(
                          name,
                          style: IosText.subheadline(color: p.label)
                              .copyWith(fontWeight: FontWeight.w600),
                        ),
                      ),
                      Text(
                        score,
                        style: IosText.subheadline(color: p.secondaryLabel)
                            .copyWith(
                          fontWeight: FontWeight.w600,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                    ],
                  ),
                ),
                if (i < items.length - 1)
                  Divider(
                    height: 0.5,
                    thickness: 0.5,
                    color: p.separator,
                  ),
              ],
            );
          }),
          const SizedBox(height: IosSpacing.s12),
          Container(
            padding: const EdgeInsets.symmetric(
              horizontal: IosSpacing.s12,
              vertical: 10,
            ),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.tertiaryFill,
            ),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  '卷面 60 分',
                  style: IosText.footnote(color: p.textBody).copyWith(
                    fontWeight: FontWeight.w600,
                    fontFeatures: IosText.tabular,
                  ),
                ),
                Text(
                  '折算 20 分',
                  style: IosText.footnote(color: p.accentDark).copyWith(
                    fontWeight: FontWeight.w700,
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDesktopSelectedOverviewCard(CelstPalette p) {
    final ready = _selectedPaper != null && !_loadingPaper;
    final online = _selectedOnline;
    final paperTitle =
        _selectedPaper?.title ?? online?.title ?? '正在加载内置真题...';
    final isLocal = online != null && online.url.startsWith('local://');
    final isReal = online != null && _isRealPaper(online);
    final sourceIcon = isLocal
        ? Icons.auto_awesome_outlined
        : (isReal || online == null
            ? Icons.menu_book_outlined
            : Icons.cloud_outlined);
    final badgeLabel = online != null ? _badgeLabelFor(online) : '真题';
    final topicText = (online?.topic?.trim().isNotEmpty == true)
        ? online!.topic!.trim()
        : (_selectedPaper?.sourceLabel?.trim().isNotEmpty == true
            ? _selectedPaper!.sourceLabel!.trim()
            : '广东高考英语听说标准卷');
    final bankCountValue =
        _onlinePapers.isNotEmpty ? '${_onlinePapers.length} 套' : '--';
    final hasYears = _availableYears.isNotEmpty;
    final spanValue = hasYears ? '${_availableYears.length} 年' : '3 大项';
    final spanLabel = hasYears ? '真题年份' : '考试板块';

    return GlassSurface(
      key: HomeScreen.desktopSelectedOverviewCardKey,
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.7),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '当前试卷',
                  style: IosText.headline(color: p.label),
                ),
              ),
              CelstPillBadge(
                label: ready ? '已就绪' : '加载中',
                color: ready ? p.greenText : p.accentDark,
                backgroundColor: ready ? p.greenBg : p.accentSoft,
                borderColor: ready ? p.greenBorder : p.accentBorder,
                leading: ready
                    ? Container(
                        width: 6,
                        height: 6,
                        decoration: BoxDecoration(
                          color: p.green,
                          shape: BoxShape.circle,
                        ),
                      )
                    : null,
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                fontSize: 11,
                fontWeight: FontWeight.w600,
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s12),
          const Spacer(),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.secondaryFill,
              side: BorderSide(color: p.borderSubtle, width: 0.5),
            ),
            child: Row(
              children: [
                Icon(sourceIcon, size: 18, color: p.accent),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        paperTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.subheadline(color: p.label)
                            .copyWith(fontWeight: FontWeight.w600),
                      ),
                      const SizedBox(height: IosSpacing.s4),
                      Row(
                        children: [
                          CelstPillBadge(
                            label: badgeLabel,
                            color: isReal || online == null
                                ? p.accentDark
                                : p.secondaryLabel,
                            backgroundColor:
                                isReal || online == null ? p.accentSoft : p.fill,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 7,
                              vertical: 2,
                            ),
                            fontSize: 11,
                            fontWeight: FontWeight.w700,
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Text(
                              topicText,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.caption1(color: p.secondaryLabel),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          const Spacer(),
          Row(
            children: [
              _buildDesktopOverviewMetricTile(
                p,
                value: bankCountValue,
                label: '题库收录',
              ),
              const SizedBox(width: IosSpacing.s8),
              _buildDesktopOverviewMetricTile(
                p,
                value: spanValue,
                label: spanLabel,
              ),
              const SizedBox(width: IosSpacing.s8),
              _buildDesktopOverviewMetricTile(
                p,
                value: '实时评分',
                label: '听说评测',
                valueColor: p.accentDark,
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildDesktopOverviewMetricTile(
    CelstPalette p, {
    required String value,
    required String label,
    Color? valueColor,
  }) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(
          horizontal: IosSpacing.s8,
          vertical: 10,
        ),
        decoration: CelstShape.squircleDecoration(
          radius: IosRadius.sm,
          color: p.tertiaryFill,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                value,
                maxLines: 1,
                style: IosText.subheadline(color: valueColor ?? p.label)
                    .copyWith(
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ),
            const SizedBox(height: 2),
            Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: IosText.caption2(color: p.secondaryLabel)
                  .copyWith(fontWeight: FontWeight.w500),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildPaperRow({
    required String title,
    String? subtitle,
    String? badge,
    bool isReal = false,
    required bool selected,
    bool locked = false,
    required IconData icon,
    required VoidCallback? onTap,
  }) {
    final p = CelstColors.of(context);
    return Material(
      color: selected ? p.accentSoft : Colors.transparent,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          child: Row(
            children: [
              Icon(
                icon,
                size: 18,
                color: selected
                    ? p.accent
                    : (locked ? p.tertiaryLabel : p.secondaryLabel),
              ),
              if (badge != null) ...[
                const SizedBox(width: IosSpacing.s8),
                CelstPillBadge(
                  label: badge,
                  color: isReal ? p.accentDark : p.secondaryLabel,
                  backgroundColor: isReal ? p.accentSoft : p.fill,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                  fontWeight: FontWeight.w700,
                ),
              ],
              const SizedBox(width: IosSpacing.s8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.footnote(
                        color: selected
                            ? p.accentDark
                            : (locked ? p.secondaryLabel : p.label),
                      ).copyWith(
                        fontWeight:
                            selected ? FontWeight.w600 : FontWeight.w500,
                      ),
                    ),
                    if (subtitle != null && subtitle.trim().isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Text(
                          subtitle.trim(),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.caption2(color: p.secondaryLabel),
                        ),
                      ),
                  ],
                ),
              ),
              if (locked)
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                  decoration: BoxDecoration(
                    color: p.orangeBg,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    border: Border.all(color: p.orangeBorder, width: 0.6),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        Icons.lock_outline_rounded,
                        size: 11,
                        color: p.orangeText,
                      ),
                      const SizedBox(width: 2),
                      CelstOpticalText(
                        'Premium',
                        style: IosText.caption2(color: p.orangeText).copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ),
                )
              else if (selected)
                Icon(Icons.check_rounded, size: 19, color: p.accent),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildMobileBody() {
    final compactHeight = MediaQuery.sizeOf(context).height < 720;
    final cardGap = compactHeight ? IosSpacing.s8 : IosSpacing.s12;
    final ctaGap = compactHeight ? IosSpacing.s12 : IosSpacing.s16;

    return ScrollConfiguration(
      behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
      child: NotificationListener<ScrollNotification>(
        onNotification: (_) => false,
        child: SingleChildScrollView(
      physics: const TopClampingBouncingScrollPhysics(),
      controller: _tabScrollCtrls[0],
      padding: celstTabScrollPadding(context),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _buildHomeHeroCard(desktop: false),
              SizedBox(height: cardGap),
              _buildBackgroundJobsBanner(),
              _buildBackgroundGradingBanner(),
              _buildStructureList(compact: true),
              SizedBox(height: cardGap),
              _buildMobilePaperCard(),
              SizedBox(height: ctaGap),
              SizedBox(
                width: double.infinity,
                height: 50,
                child: PressableScale(
                  enabled: _selectedPaper != null && !_loadingPaper,
                  child: ElevatedButton.icon(
                    onPressed: (_selectedPaper == null || _loadingPaper)
                        ? null
                        : _enterSoundCheck,
                    icon: const Icon(Icons.mic_none_rounded, size: 20),
                    label: CelstOpticalText(
                      '进入考试',
                      style: IosText.callout(color: Colors.white)
                          .copyWith(fontWeight: FontWeight.w600),
                    ),
                  ),
                ),
              ),
              SectionTrainingEmbeddedSection(
                catalogPapers: _onlinePapers
                    .where(
                      (e) =>
                          e.category != 'online_bank' &&
                          e.category != 'online_feed',
                    )
                    .toList(),
                sectionAiEntries: _sectionAiEntries,
                onOpenSection: _openSectionTrainingDetail,
                desktop: false,
              ),
              _buildOnlineFeedSection(desktop: false),
            ],
          ),
        ),
      ),
      ),
      ),
    );
  }

  Widget _buildStructureList({required bool compact}) {
    final p = CelstColors.of(context);
    const items = [
      ('Part A', '模仿朗读', '20分'),
      ('Part B', '角色扮演', '16分'),
      ('Part C', '故事复述', '24分'),
    ];
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.md,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: EdgeInsets.symmetric(
        horizontal: compact ? 14 : 18,
        vertical: compact ? 10 : 12,
      ),
      child: Column(
        children: List.generate(items.length, (i) {
          final (code, name, score) = items[i];
          return Column(
            children: [
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Row(
                  children: [
                    CelstPillBadge(
                      label: code,
                      color: p.accentDark,
                      backgroundColor: p.accentSoft,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 9,
                        vertical: 3,
                      ),
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                    ),
                    const SizedBox(width: IosSpacing.s12),
                    Expanded(
                      child: Text(
                        name,
                        style: IosText.subheadline(color: p.label)
                            .copyWith(fontWeight: FontWeight.w600),
                      ),
                    ),
                    Text(
                      score,
                      style: IosText.footnote(color: p.secondaryLabel).copyWith(
                        fontWeight: FontWeight.w600,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                  ],
                ),
              ),
              if (i < items.length - 1)
                Divider(height: 0.5, thickness: 0.5, color: p.separator),
            ],
          );
        }),
      ),
    );
  }

  Widget _buildMobileSecondaryActionButton({
    required IconData icon,
    required String label,
    required VoidCallback? onPressed,
  }) {
    final p = CelstColors.of(context);
    return SizedBox(
      height: IosSpacing.s44,
      child: PressableScale(
        enabled: onPressed != null,
        child: OutlinedButton(
          onPressed: onPressed,
          style: OutlinedButton.styleFrom(
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s12),
            minimumSize: const Size(IosSpacing.s44, IosSpacing.s44),
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, size: 17),
              const SizedBox(width: 6),
              Flexible(
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    label,
                    maxLines: 1,
                    style: IosText.subheadline(color: p.accent)
                        .copyWith(fontWeight: FontWeight.w600),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildMobilePaperCard() {
    final p = CelstColors.of(context);
    final filtered = _filteredOnlinePapers;
    final activeEntry = _selectedOnline ??
        (filtered.isNotEmpty
            ? filtered.first
            : (_onlinePapers.isNotEmpty ? _onlinePapers.first : null));
    final isCatalogLoading = _onlinePapers.isEmpty;

    return GlassSurface(
      key: HomeScreen.mobilePaperCardKey,
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.symmetric(vertical: IosSpacing.s16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s16),
            child: Row(
              children: [
                Text(
                  '当前试卷',
                  style: IosText.footnote(color: p.secondaryLabel)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
                const Spacer(),
                if (_buildFreeQuotaChip() case final chip?) Flexible(child: chip),
              ],
            ),
          ),
          const SizedBox(height: IosSpacing.s4),
          _buildFilterChips(compact: true, horizontalPadding: IosSpacing.s16),
          const SizedBox(height: IosSpacing.s8),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Material(
                  color: Colors.transparent,
                  child: ClipPath(
                    clipper: ShapeBorderClipper(
                      shape: CelstShape.squircle(IosRadius.sm),
                    ),
                    child: DecoratedBox(
                      decoration: CelstShape.squircleDecoration(
                        radius: IosRadius.sm,
                        color: p.secondaryFill,
                      ),
                      child: CelstGroupedRow(
                        title: '选择试题',
                        subtitle: activeEntry != null
                            ? _displayTitleFor(activeEntry)
                            : '正在加载真题题库...',
                        subtitleMaxLines: 1,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 14,
                          vertical: 10,
                        ),
                        trailing: Icon(
                          Icons.unfold_more_rounded,
                          size: 20,
                          color: isCatalogLoading
                              ? p.tertiaryLabel
                              : p.secondaryLabel,
                        ),
                        onTap: (isCatalogLoading || _loadingPaper)
                            ? null
                            : _openPaperPickerSheet,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: IosSpacing.s16),
                LayoutBuilder(
                  builder: (ctx, constraints) {
                    final textScale = MediaQuery.textScalerOf(ctx).scale(14.0) / 14.0;
                    final stackVertically = constraints.maxWidth < 276 ||
                        (constraints.maxWidth < 340 && textScale >= 1.25);
                    final aiBtn = _buildMobileSecondaryActionButton(
                      icon: Icons.auto_awesome_rounded,
                      label: 'AI 生成新卷',
                      onPressed: (_generatingPaper || _loadingPaper)
                          ? null
                          : _openAiGenerateDialog,
                    );
                    final importBtn = _buildMobileSecondaryActionButton(
                      icon: Icons.folder_open_rounded,
                      label: '导入试卷',
                      onPressed: (_loadingPaper || _generatingPaper)
                          ? null
                          : _importZipPaper,
                    );
                    if (stackVertically) {
                      return Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          aiBtn,
                          const SizedBox(height: 10),
                          importBtn,
                        ],
                      );
                    }
                    return Row(
                      children: [
                        Expanded(child: aiBtn),
                        const SizedBox(width: 10),
                        Expanded(child: importBtn),
                      ],
                    );
                  },
                ),
                if (_loadingPaper) ...[
                  const SizedBox(height: IosSpacing.s12),
                  LinearProgressIndicator(color: p.accent),
                ],
                if (_statusMessage != null) ...[
                  const SizedBox(height: 10),
                  Text(
                    _statusMessage!,
                    style: IosText.caption1(color: p.accentDark)
                        .copyWith(fontWeight: FontWeight.w600),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _PaperGroup {
  final String key;
  final String title;
  final List<OnlinePaperEntry> entries;

  const _PaperGroup({
    required this.key,
    required this.title,
    required this.entries,
  });
}

/// iOS bottom sheet displaying year-grouped inset paper lists + search box.
class _PaperPickerSheet extends StatefulWidget {
  final List<OnlinePaperEntry> papers;
  final String? selectedPaperId;
  final String initialYearKey;
  final bool Function(OnlinePaperEntry entry)? isLocked;

  const _PaperPickerSheet({
    required this.papers,
    required this.selectedPaperId,
    required this.initialYearKey,
    this.isLocked,
  });

  @override
  State<_PaperPickerSheet> createState() => _PaperPickerSheetState();
}

class _PaperPickerSheetState extends State<_PaperPickerSheet> {
  final TextEditingController _searchCtrl = TextEditingController();
  final Map<String, GlobalKey> _groupKeys = {};
  String _query = '';

  @override
  void initState() {
    super.initState();
    if (widget.initialYearKey != 'all') {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final ctx = _groupKeys[widget.initialYearKey]?.currentContext;
        if (ctx != null && mounted) {
          Scrollable.ensureVisible(
            ctx,
            alignment: 0.0,
            duration: Duration.zero,
          );
        }
      });
    }
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    super.dispose();
  }

  List<_PaperGroup> _buildGroups() {
    final q = _query.trim().toLowerCase();
    final filtered = q.isEmpty
        ? widget.papers
        : widget.papers.where((e) {
            final hay =
                '${e.title} ${e.topic ?? ''} ${e.year ?? ''} ${e.id}'.toLowerCase();
            return hay.contains(q);
          }).toList();

    final locals = <OnlinePaperEntry>[];
    final byYear = <int, List<OnlinePaperEntry>>{};
    final others = <OnlinePaperEntry>[];

    for (final e in filtered) {
      if (e.url.startsWith('local://')) {
        locals.add(e);
      } else if (e.year != null && e.year! > 2000) {
        byYear.putIfAbsent(e.year!, () => []).add(e);
      } else {
        others.add(e);
      }
    }

    final groups = <_PaperGroup>[];
    if (locals.isNotEmpty) {
      groups.add(_PaperGroup(key: 'local', title: '本地 / AI 模拟卷', entries: locals));
    }
    final sortedYears = byYear.keys.toList()..sort((a, b) => b.compareTo(a));
    for (final y in sortedYears) {
      groups.add(_PaperGroup(key: '$y', title: '$y 年真题', entries: byYear[y]!));
    }
    if (others.isNotEmpty) {
      groups.add(_PaperGroup(key: 'other', title: '其他试卷', entries: others));
    }
    return groups;
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final screenH = MediaQuery.sizeOf(context).height;
    final sheetHeight = math.min(560.0, screenH * 0.76);
    final groups = _buildGroups();

    return SizedBox(
      height: sheetHeight,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 2, 12, 8),
            child: Row(
              children: [
                Text('选择试题', style: IosText.headline(color: p.label)),
                if (widget.initialYearKey != 'all') ...[
                  const SizedBox(width: 8),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                    decoration: BoxDecoration(
                      color: p.accentSoft,
                      borderRadius: BorderRadius.circular(IosRadius.capsule),
                      border: Border.all(color: p.accentBorder, width: 0.6),
                    ),
                    child: Text(
                      '${widget.initialYearKey} 年',
                      style: IosText.caption2(color: p.accentDark).copyWith(
                        fontWeight: FontWeight.w600,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                  ),
                ],
                const Spacer(),
                IconButton(
                  onPressed: () => Navigator.of(context).pop(),
                  icon: Icon(
                    Icons.close_rounded,
                    size: 20,
                    color: p.secondaryLabel,
                  ),
                  tooltip: '关闭',
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
            child: Container(
              height: 38,
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.sm,
                color: p.tertiaryFill,
              ),
              child: TextField(
                controller: _searchCtrl,
                onChanged: (v) => setState(() => _query = v),
                style: IosText.subheadline(color: p.label),
                decoration: InputDecoration(
                  hintText: '搜索年份、卷别或话题',
                  hintStyle: IosText.subheadline(color: p.tertiaryLabel),
                  prefixIcon: Icon(
                    Icons.search_rounded,
                    size: 18,
                    color: p.secondaryLabel,
                  ),
                  suffixIcon: _query.isNotEmpty
                      ? IconButton(
                          onPressed: () {
                            _searchCtrl.clear();
                            setState(() => _query = '');
                          },
                          icon: Icon(
                            Icons.cancel_rounded,
                            size: 16,
                            color: p.tertiaryLabel,
                          ),
                        )
                      : null,
                  border: InputBorder.none,
                  isDense: true,
                  contentPadding: const EdgeInsets.symmetric(vertical: 9),
                ),
              ),
            ),
          ),
          Expanded(
            child: groups.isEmpty
                ? Center(
                    child: Text(
                      '未找到匹配的试卷',
                      style: IosText.footnote(color: p.secondaryLabel),
                    ),
                  )
                : SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (var gIdx = 0; gIdx < groups.length; gIdx++) ...[
                          Container(
                            key: _groupKeys.putIfAbsent(
                              groups[gIdx].key,
                              GlobalKey.new,
                            ),
                            child: CelstGroupedList(
                              header: groups[gIdx].title,
                              dividerIndent: IosSpacing.s16,
                              children: groups[gIdx].entries.map((entry) {
                                final selected =
                                    entry.id == widget.selectedPaperId;
                                final locked =
                                    widget.isLocked?.call(entry) == true;
                                return CelstGroupedRow(
                                  title: entry.title,
                                  subtitle: entry.topic,
                                  subtitleMaxLines: 1,
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: IosSpacing.s16,
                                    vertical: 10,
                                  ),
                                  trailing: locked
                                      ? Container(
                                          padding: const EdgeInsets.symmetric(
                                            horizontal: 7,
                                            vertical: 2,
                                          ),
                                          decoration: BoxDecoration(
                                            color: p.orangeBg,
                                            borderRadius: BorderRadius.circular(
                                              IosRadius.capsule,
                                            ),
                                            border: Border.all(
                                              color: p.orangeBorder,
                                              width: 0.6,
                                            ),
                                          ),
                                          child: Row(
                                            mainAxisSize: MainAxisSize.min,
                                            children: [
                                              Icon(
                                                Icons.lock_outline_rounded,
                                                size: 11,
                                                color: p.orangeText,
                                              ),
                                              const SizedBox(width: 2),
                                              CelstOpticalText(
                                                'Premium',
                                                style: IosText.caption2(
                                                  color: p.orangeText,
                                                ).copyWith(
                                                  fontWeight: FontWeight.w700,
                                                ),
                                              ),
                                            ],
                                          ),
                                        )
                                      : (selected
                                          ? Icon(
                                              Icons.check_rounded,
                                              size: 20,
                                              color: p.accent,
                                            )
                                          : null),
                                  onTap: () {
                                    triggerIosHaptic(selection: true);
                                    Navigator.of(context).pop(entry);
                                  },
                                );
                              }).toList(),
                            ),
                          ),
                          if (gIdx < groups.length - 1)
                            const SizedBox(height: IosSpacing.s16),
                        ],
                      ],
                    ),
                  ),
          ),
        ],
      ),
    );
  }
}
