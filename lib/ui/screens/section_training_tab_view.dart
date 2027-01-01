import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/ai/background_paper_job_manager.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/notifications/local_notification_service.dart';
import '../../core/papers/paper_repository.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/ai_generation_progress_view.dart';
import '../widgets/ai_paper_ready_dialog.dart';
import '../widgets/difficulty_spectrum_bar.dart';
import '../widgets/tab_hero_card.dart';
import 'pro_membership_page.dart';

class _SectionMeta {
  final ExamSection section;
  final IconData icon;
  final Color color;
  final String title;
  final String shortDesc;

  const _SectionMeta({
    required this.section,
    required this.icon,
    required this.color,
    required this.title,
    required this.shortDesc,
  });
}

_SectionMeta _metaForSection(ExamSection sec, CelstPalette p) => switch (sec) {
      ExamSection.partA => _SectionMeta(
          section: sec,
          icon: Icons.record_voice_over_rounded,
          color: p.green,
          title: 'Part A · 模仿朗读特训',
          shortDesc: '20 分 · 视频跟读、音素纠音与语速节奏训练',
        ),
      ExamSection.partB => _SectionMeta(
          section: sec,
          icon: Icons.forum_rounded,
          color: p.indigo,
          title: 'Part B · 角色扮演特训',
          shortDesc: '16 分 · 三问句型专项与五答快速反应训练',
        ),
      _ => _SectionMeta(
          section: ExamSection.partC,
          icon: Icons.auto_stories_rounded,
          color: p.orange,
          title: 'Part C · 故事复述特训',
          shortDesc: '24 分 · 要点抓取、笔记速记与连贯复述训练',
        ),
    };

/// Shows an iOS frosted-glass bottom sheet letting the user pick Part A / B / C
/// before entering [SectionTrainingDetailPage].
Future<ExamSection?> showSectionTrainingPickerSheet(BuildContext context) {
  triggerIosHaptic(selection: true);
  return showCelstSheet<ExamSection>(
    context: context,
    builder: (ctx) {
      final p = CelstColors.of(ctx);
      final items = <(ExamSection, IconData, Color, String)>[
        (
          ExamSection.partA,
          Icons.record_voice_over_rounded,
          p.green,
          'Part A · 模仿朗读',
        ),
        (
          ExamSection.partB,
          Icons.forum_rounded,
          p.indigo,
          'Part B · 角色扮演',
        ),
        (
          ExamSection.partC,
          Icons.auto_stories_rounded,
          p.orange,
          'Part C · 故事复述',
        ),
      ];
      return Padding(
        padding: const EdgeInsets.fromLTRB(
          IosSpacing.s16,
          IosSpacing.s4,
          IosSpacing.s16,
          IosSpacing.s16,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '选择特训板块',
              textAlign: TextAlign.center,
              style: IosText.headline(color: p.label),
            ),
            const SizedBox(height: IosSpacing.s12),
            CelstGroupedList(
              children: [
                for (final (section, icon, color, title) in items)
                  CelstGroupedRow(
                    icon: icon,
                    iconBg: color,
                    title: title,
                    showChevron: true,
                    onTap: () {
                      triggerIosHaptic(selection: true);
                      Navigator.of(ctx).pop(section);
                    },
                  ),
              ],
            ),
          ],
        ),
      );
    },
  );
}

/// Section Training (板块特训) first-level directory tab:
/// - Clean iOS navigation cards for Part A / Part B / Part C
/// - Tapping any part pushes [SectionTrainingDetailPage]
class SectionTrainingTabView extends StatefulWidget {
  final ScrollController? scrollController;
  final List<OnlinePaperEntry> catalogPapers;
  final List<OnlinePaperEntry> onlineFeedPapers;
  final Map<String, CelstPaper> paperCache;
  final Set<String> sessionGeneratedAiPaperIds;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final XfKeyPool keyPool;
  final AuthController? authController;
  final ExamSection initialSection;
  final int openDetailSeq;
  final ValueChanged<ExamSection>? onSectionChanged;
  final void Function(CelstPaper paper, ExamSection section) onStartTraining;
  final bool Function(OnlinePaperEntry entry)? isPaperLocked;
  final void Function(CelstPaper paper)? onAiSectionPaperGenerated;

  const SectionTrainingTabView({
    super.key,
    this.scrollController,
    required this.catalogPapers,
    this.onlineFeedPapers = const [],
    required this.paperCache,
    required this.sessionGeneratedAiPaperIds,
    required this.paperRepository,
    this.aiPaperService,
    required this.keyPool,
    this.authController,
    this.initialSection = ExamSection.partA,
    this.openDetailSeq = 0,
    this.onSectionChanged,
    required this.onStartTraining,
    this.isPaperLocked,
    this.onAiSectionPaperGenerated,
  });

  @override
  State<SectionTrainingTabView> createState() => _SectionTrainingTabViewState();
}

class _SectionTrainingTabViewState extends State<SectionTrainingTabView> {
  // Generated single-section AI items scoped per section (retained across pushes/pops)
  final Map<ExamSection, List<OnlinePaperEntry>> _sectionAiEntries = {
    ExamSection.partA: <OnlinePaperEntry>[],
    ExamSection.partB: <OnlinePaperEntry>[],
    ExamSection.partC: <OnlinePaperEntry>[],
  };
  int _lastHandledOpenSeq = 0;

  @override
  void initState() {
    super.initState();
    _lastHandledOpenSeq = widget.openDetailSeq;
  }

  @override
  void didUpdateWidget(covariant SectionTrainingTabView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.openDetailSeq != _lastHandledOpenSeq) {
      _lastHandledOpenSeq = widget.openDetailSeq;
      final target = widget.initialSection.isSectionTraining
          ? widget.initialSection
          : ExamSection.partA;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _openSectionDetail(target);
      });
    }
  }

  void _openSectionDetail(ExamSection section) {
    triggerIosHaptic(selection: true);
    widget.onSectionChanged?.call(section);
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => SectionTrainingDetailPage(
          section: section,
          catalogPapers: widget.catalogPapers
              .where(
                (e) =>
                    e.category != 'online_bank' && e.category != 'online_feed',
              )
              .toList(),
          sectionAiEntries: _sectionAiEntries[section] ?? const [],
          paperCache: widget.paperCache,
          sessionGeneratedAiPaperIds: widget.sessionGeneratedAiPaperIds,
          paperRepository: widget.paperRepository,
          aiPaperService: widget.aiPaperService,
          keyPool: widget.keyPool,
          authController: widget.authController,
          isPaperLocked: widget.isPaperLocked,
          onStartTraining: widget.onStartTraining,
          onAiEntryAdded: (entry) {
            if (!mounted) return;
            setState(() {
              _sectionAiEntries[section] = [
                entry,
                ...(_sectionAiEntries[section] ?? const [])
                    .where((e) => e.id != entry.id),
              ];
            });
          },
          onAiSectionPaperGenerated: widget.onAiSectionPaperGenerated,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    const sections = [ExamSection.partA, ExamSection.partB, ExamSection.partC];

    return ScrollConfiguration(
      behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
      child: SingleChildScrollView(
        controller: widget.scrollController,
        physics: const BouncingScrollPhysics(),
        padding: celstTabScrollPadding(context),
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                CelstTabHeroCard(
                  leading: CelstTabHeroBadge.icon(
                    icon: Icons.layers_rounded,
                    gradientColors: [p.indigo, p.accent],
                  ),
                  title: '板块特训',
                  subtitle: '按题型拆分专项突破，点击进入题库与 AI 特训',
                ),
                SizedBox(height: desktop ? 16 : 12),
                for (var i = 0; i < sections.length; i++) ...[
                  Builder(
                    builder: (_) {
                      final meta = _metaForSection(sections[i], p);
                      final realCount = widget.catalogPapers
                          .where(
                            (e) =>
                                e.category != 'online_bank' &&
                                e.category != 'online_feed',
                          )
                          .length;
                      final totalCount = realCount +
                          (_sectionAiEntries[meta.section]?.length ?? 0);
                      return PressableScale(
                        child: GlassSurface(
                          material: GlassMaterial.regular,
                          shape: CelstShape.squircle(
                            IosRadius.lg,
                            side: BorderSide(color: p.borderSubtle, width: 0.7),
                          ),
                          backdrop: false,
                          sheen: false,
                          elevated: false,
                          child: InkWell(
                            borderRadius: BorderRadius.circular(IosRadius.lg),
                            onTap: () => _openSectionDetail(meta.section),
                            child: Padding(
                              padding: EdgeInsets.all(desktop ? 18 : 15),
                              child: Row(
                                children: [
                                  Container(
                                    width: desktop ? 48 : 44,
                                    height: desktop ? 48 : 44,
                                    alignment: Alignment.center,
                                    decoration: CelstShape.squircleDecoration(
                                      radius: IosRadius.sm,
                                      gradient: LinearGradient(
                                        begin: Alignment.topLeft,
                                        end: Alignment.bottomRight,
                                        colors: [
                                          Color.lerp(
                                                meta.color,
                                                Colors.white,
                                                0.16,
                                              ) ??
                                              meta.color,
                                          meta.color,
                                        ],
                                      ),
                                    ),
                                    child: Icon(
                                      meta.icon,
                                      size: desktop ? 24 : 22,
                                      color: Colors.white,
                                    ),
                                  ),
                                  const SizedBox(width: IosSpacing.s12),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Row(
                                          children: [
                                            Flexible(
                                              child: Text(
                                                meta.title,
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                                style: IosText.headline(
                                                  color: p.label,
                                                ).copyWith(fontSize: 16),
                                              ),
                                            ),
                                            const SizedBox(width: 8),
                                            Container(
                                              padding:
                                                  const EdgeInsets.symmetric(
                                                horizontal: 7,
                                                vertical: 2,
                                              ),
                                              decoration: BoxDecoration(
                                                color: meta.color.withValues(
                                                  alpha: 0.14,
                                                ),
                                                borderRadius:
                                                    BorderRadius.circular(
                                                  IosRadius.capsule,
                                                ),
                                              ),
                                              child: Text(
                                                '$totalCount 题',
                                                style: IosText.caption2(
                                                  color: meta.color,
                                                ).copyWith(
                                                  fontWeight: FontWeight.w700,
                                                  fontFeatures: IosText.tabular,
                                                ),
                                              ),
                                            ),
                                          ],
                                        ),
                                        const SizedBox(height: 4),
                                        Text(
                                          meta.shortDesc,
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: IosText.footnote(
                                            color: p.secondaryLabel,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  Icon(
                                    Icons.chevron_right_rounded,
                                    size: 22,
                                    color: p.tertiaryLabel,
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      );
                    },
                  ),
                  if (i < sections.length - 1) const SizedBox(height: 12),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Compact embedded Section Training cards for HomeScreen, visually isolated
/// from the Full-Paper Mock Exam area.
class SectionTrainingEmbeddedSection extends StatelessWidget {
  final List<OnlinePaperEntry> catalogPapers;
  final Map<ExamSection, List<OnlinePaperEntry>> sectionAiEntries;
  final ValueChanged<ExamSection> onOpenSection;
  final bool desktop;

  const SectionTrainingEmbeddedSection({
    super.key,
    required this.catalogPapers,
    required this.sectionAiEntries,
    required this.onOpenSection,
    required this.desktop,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    const sections = [ExamSection.partA, ExamSection.partB, ExamSection.partC];

    Widget buildCard(ExamSection sec) {
      final meta = _metaForSection(sec, p);
      final realCount = catalogPapers
          .where(
            (e) => e.category != 'online_bank' && e.category != 'online_feed',
          )
          .length;
      final totalCount =
          realCount + (sectionAiEntries[sec]?.length ?? 0);
      return PressableScale(
        child: GlassSurface(
          material: GlassMaterial.regular,
          shape: CelstShape.squircle(
            IosRadius.lg,
            side: BorderSide(color: p.borderSubtle, width: 0.7),
          ),
          backdrop: false,
          sheen: false,
          elevated: false,
          child: InkWell(
            borderRadius: BorderRadius.circular(IosRadius.lg),
            onTap: () {
              triggerIosHaptic(selection: true);
              onOpenSection(sec);
            },
            child: Padding(
              padding: EdgeInsets.all(desktop ? 16 : 14),
              child: Row(
                children: [
                  Container(
                    width: desktop ? 44 : 42,
                    height: desktop ? 44 : 42,
                    alignment: Alignment.center,
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      gradient: LinearGradient(
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                        colors: [
                          Color.lerp(meta.color, Colors.white, 0.16) ??
                              meta.color,
                          meta.color,
                        ],
                      ),
                    ),
                    child: Icon(
                      meta.icon,
                      size: desktop ? 22 : 20,
                      color: Colors.white,
                    ),
                  ),
                  const SizedBox(width: IosSpacing.s12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Row(
                          children: [
                            Flexible(
                              child: Text(
                                meta.title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.headline(color: p.label)
                                    .copyWith(fontSize: 15),
                              ),
                            ),
                            const SizedBox(width: 6),
                            CelstPillBadge(
                              label: '$totalCount 题',
                              color: meta.color,
                              backgroundColor: meta.color.withValues(alpha: 0.14),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              fontWeight: FontWeight.w700,
                            ),
                          ],
                        ),
                        const SizedBox(height: 3),
                        Text(
                          meta.shortDesc,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.caption1(color: p.secondaryLabel),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                  Icon(
                    Icons.chevron_right_rounded,
                    size: 20,
                    color: p.tertiaryLabel,
                  ),
                ],
              ),
            ),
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
                color: p.indigo,
                borderRadius: BorderRadius.circular(2),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                '板块特训',
                style: IosText.headline(color: p.label),
              ),
            ),
          ],
        ),
        const SizedBox(height: IosSpacing.s12),
        if (desktop)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var i = 0; i < sections.length; i++) ...[
                Expanded(child: buildCard(sections[i])),
                if (i < sections.length - 1) const SizedBox(width: 12),
              ],
            ],
          )
        else
          Column(
            children: [
              for (var i = 0; i < sections.length; i++) ...[
                buildCard(sections[i]),
                if (i < sections.length - 1) const SizedBox(height: 10),
              ],
            ],
          ),
      ],
    );
  }
}

/// Second-level detail page for a specific exam section (Part A / Part B / Part C).
/// Features:
/// - Equal-width `开始X特训` and `AI 生成 X 专项` buttons (no random button)
/// - Fixed-height scrollable slice list showing at most 5.5 items (no expand button)
class SectionTrainingDetailPage extends StatefulWidget {
  static const Key sliceListKey = ValueKey('section-slice-scroll-list');
  static const double sliceRowHeight = 62.0;
  static const double sliceDividerHeight = 0.5;
  static const double maxVisibleRows = 5.5;

  final ExamSection section;
  final List<OnlinePaperEntry> catalogPapers;
  final List<OnlinePaperEntry> sectionAiEntries;
  final Map<String, CelstPaper> paperCache;
  final Set<String> sessionGeneratedAiPaperIds;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final BackgroundPaperJobManager? backgroundJobManager;
  final bool handleReadyPaperPrompt;
  final XfKeyPool keyPool;
  final AuthController? authController;
  final bool Function(OnlinePaperEntry entry)? isPaperLocked;
  final void Function(CelstPaper paper, ExamSection section) onStartTraining;
  final Future<bool> Function(CelstPaper paper, ExamSection section)?
      onStartTrainingAsync;
  final ValueChanged<OnlinePaperEntry>? onAiEntryAdded;
  final void Function(CelstPaper paper)? onAiSectionPaperGenerated;

  const SectionTrainingDetailPage({
    super.key,
    required this.section,
    required this.catalogPapers,
    required this.sectionAiEntries,
    required this.paperCache,
    required this.sessionGeneratedAiPaperIds,
    required this.paperRepository,
    this.aiPaperService,
    this.backgroundJobManager,
    this.handleReadyPaperPrompt = true,
    required this.keyPool,
    this.authController,
    this.isPaperLocked,
    required this.onStartTraining,
    this.onStartTrainingAsync,
    this.onAiEntryAdded,
    this.onAiSectionPaperGenerated,
  });

  @override
  State<SectionTrainingDetailPage> createState() =>
      _SectionTrainingDetailPageState();
}

class _SectionTrainingDetailPageState extends State<SectionTrainingDetailPage> {
  late List<OnlinePaperEntry> _localAiEntries;
  List<OnlinePaperEntry> _fetchedCatalog = const [];
  List<OnlinePaperEntry> _onlineBankEntries = const [];
  bool _loadingCatalog = false;
  bool _loadingOnlineBank = false;
  double _onlineBankRefreshTurns = 0.0;
  Timer? _onlineBankMinSpinTimer;
  Completer<void>? _onlineBankMinSpinCompleter;
  String _selectedYear = 'all';
  String? _selectedPaperId;
  static const Duration _kFailureNoticeDuration = Duration(seconds: 3);
  bool _loadingPaper = false;
  bool _generating = false;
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
  AiGenerationCancelToken? _cancelToken;
  int _genSeq = 0;

  String get _onlineBankApiBase =>
      (widget.authController?.apiBaseUrl ??
              widget.aiPaperService?.config.apiBaseUrl ??
              '')
          .trim();

  String get _onlineBankKind => switch (widget.section) {
        ExamSection.partA => 'part_a',
        ExamSection.partB => 'part_b',
        ExamSection.partC => 'part_c',
        ExamSection.full => 'full',
      };

  @override
  void initState() {
    super.initState();
    _localAiEntries = List<OnlinePaperEntry>.from(widget.sectionAiEntries);
    _fetchedCatalog = List<OnlinePaperEntry>.from(widget.catalogPapers);
    _ensureDefaultSelection();
    if (_fetchedCatalog.isEmpty) {
      unawaited(_loadCatalogFallback());
    }
    unawaited(_loadOnlineBank());
  }

  Future<void> _loadCatalogFallback() async {
    setState(() => _loadingCatalog = true);
    try {
      final items = await widget.paperRepository.fetchOnlineCatalog();
      if (!mounted) return;
      setState(() {
        _fetchedCatalog = items;
        _ensureDefaultSelection();
      });
    } catch (_) {
    } finally {
      if (mounted) setState(() => _loadingCatalog = false);
    }
  }

  Future<void> _startOnlineBankMinSpin(Duration duration) {
    _cancelOnlineBankMinSpin();
    final completer = Completer<void>();
    _onlineBankMinSpinCompleter = completer;
    _onlineBankMinSpinTimer = Timer(duration, () {
      if (!completer.isCompleted) completer.complete();
    });
    return completer.future;
  }

  void _cancelOnlineBankMinSpin() {
    _onlineBankMinSpinTimer?.cancel();
    _onlineBankMinSpinTimer = null;
    final c = _onlineBankMinSpinCompleter;
    _onlineBankMinSpinCompleter = null;
    if (c != null && !c.isCompleted) {
      c.complete();
    }
  }

  Future<void> _loadOnlineBank({bool fromUserTap = false}) async {
    if (_loadingOnlineBank) return;
    final apiBase = _onlineBankApiBase;
    Future<void>? minSpinFuture;
    if (fromUserTap) {
      final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
      triggerIosHaptic(selection: true);
      setState(() {
        _loadingOnlineBank = true;
        _onlineBankRefreshTurns += 1.0;
      });
      if (!disableAnim) {
        minSpinFuture =
            _startOnlineBankMinSpin(const Duration(milliseconds: 520));
      }
    } else {
      if (apiBase.isEmpty) return;
      _loadingOnlineBank = true;
    }
    if (apiBase.isEmpty) {
      if (minSpinFuture != null) await minSpinFuture;
      if (mounted) {
        setState(() => _loadingOnlineBank = false);
      } else {
        _loadingOnlineBank = false;
      }
      return;
    }
    try {
      final items = await widget.paperRepository.fetchOnlineBank(
        apiBase,
        kind: _onlineBankKind,
        limit: 20,
      );
      if (minSpinFuture != null) await minSpinFuture;
      if (!mounted) return;
      if (items.isNotEmpty) {
        setState(() => _onlineBankEntries = items);
      }
    } catch (_) {
      if (minSpinFuture != null) await minSpinFuture;
    } finally {
      if (mounted) {
        setState(() => _loadingOnlineBank = false);
      } else {
        _loadingOnlineBank = false;
      }
    }
  }

  @override
  void dispose() {
    _cancelToken?.cancel();
    _cancelToken = null;
    _cancelOnlineBankMinSpin();
    _clearStatusMessageTimer();
    super.dispose();
  }

  bool _isLocked(OnlinePaperEntry entry) =>
      widget.isPaperLocked?.call(entry) == true;

  List<OnlinePaperEntry> get _allEntries {
    final aiIds = _localAiEntries.map((e) => e.id).toSet();
    final source =
        _fetchedCatalog.isNotEmpty ? _fetchedCatalog : widget.catalogPapers;
    final base = source.where(
      (e) =>
          !aiIds.contains(e.id) &&
          e.category != 'online_bank' &&
          e.category != 'online_feed',
    );
    return [..._localAiEntries, ...base];
  }

  List<int> get _availableYears {
    final source =
        (_fetchedCatalog.isNotEmpty ? _fetchedCatalog : widget.catalogPapers)
            .where(
      (e) => e.category != 'online_bank' && e.category != 'online_feed',
    );
    final years = <int>{};
    for (final e in source) {
      if (e.year != null && e.year! > 2000) years.add(e.year!);
    }
    return years.toList()..sort((a, b) => b.compareTo(a));
  }

  List<OnlinePaperEntry> get _filteredEntries {
    final all = _allEntries;
    if (_selectedYear == 'all') return all;
    if (_selectedYear == 'ai') {
      return all.where((e) => e.url.startsWith('local://')).toList();
    }
    final y = int.tryParse(_selectedYear);
    if (y == null) return all;
    return all.where((e) => e.year == y).toList();
  }

  void _ensureDefaultSelection() {
    final all = _allEntries;
    if (all.isEmpty) return;
    final unlocked = all.where((e) => !_isLocked(e)).toList();
    _selectedPaperId = (unlocked.isNotEmpty ? unlocked.first : all.first).id;
  }

  OnlinePaperEntry? get _selectedEntry {
    final list = _filteredEntries;
    if (list.isEmpty) return null;
    for (final e in list) {
      if (e.id == _selectedPaperId) return e;
    }
    final unlocked = list.where((e) => !_isLocked(e)).toList();
    return unlocked.isNotEmpty ? unlocked.first : list.first;
  }

  bool _openingProPage = false;

  Future<void> _promptUpgrade(String reason) async {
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

  Future<void> _confirmAndStartOnlineResource(OnlinePaperEntry entry) async {
    if (_loadingPaper || _generating) return;
    if (_isLocked(entry)) {
      await _promptUpgrade(
        '免费版账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成题目，开通 Premium 解锁全部 48 套历年真题专项特训。',
      );
      return;
    }
    final user = widget.authController?.user;
    if (user != null && !user.isProActive && !user.hasDailyExamRemaining) {
      await _promptUpgrade(
        '免费版账号每天最多进行 2 次模考或特训，今日次数已用完，开通 Premium 享无限次练习。',
      );
      return;
    }
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text(
            '进入${widget.section.shortLabel}练习？',
            style: IosText.headline(color: p.label),
          ),
          content: Text(
            '将加载「${entry.title}」并直接开始练习。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel).copyWith(height: 1.5),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('开始练习'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (confirmed != true || !mounted) return;
    await _startEntry(entry);
  }

  Future<void> _startEntry(OnlinePaperEntry entry) async {
    if (_loadingPaper || _generating) return;
    // Unlock browser AudioContext synchronously inside the user gesture.
    unlockAudioOnUserGesture();
    if (_isLocked(entry)) {
      await _promptUpgrade(
        '免费版账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成题目，开通 Premium 解锁全部 48 套历年真题专项特训。',
      );
      return;
    }
    final user = widget.authController?.user;
    if (user != null && !user.isProActive && !user.hasDailyExamRemaining) {
      await _promptUpgrade(
        '免费版账号每天最多进行 2 次模考或特训，今日次数已用完，开通 Premium 享无限次练习。',
      );
      return;
    }

    setState(() {
      _loadingPaper = true;
      _selectedPaperId = entry.id;
      _setStatusMessage('正在加载${widget.section.shortLabel}特训内容...');
    });

    try {
      CelstPaper? paper = widget.paperCache[entry.id];
      if (paper == null) {
        paper = await widget.paperRepository.downloadOnlinePaper(entry);
        widget.paperCache[entry.id] = paper;
      }
      if (!mounted) return;
      setState(() => _setStatusMessage(null));
      if (widget.onStartTrainingAsync != null) {
        await widget.onStartTrainingAsync!(paper, widget.section);
      } else {
        widget.onStartTraining(paper, widget.section);
      }
    } catch (_) {
      if (!mounted) return;
      _showFailureNotice(statusMessage: '加载题目失败，请稍后重试');
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
  }

  Future<void> _openAiSectionDialog() async {
    if (widget.backgroundJobManager?.hasActiveJob == true) {
      CelstToast.show(context, '当前账号已有正在生成的试卷，请等待完成后再试');
      return;
    }
    final user = widget.authController?.user;
    final blockedByFreeAiLimit = user != null &&
        !user.isProActive &&
        (!user.canGenerateAiPaper || widget.sessionGeneratedAiPaperIds.isNotEmpty);
    if (blockedByFreeAiLimit) {
      await _promptUpgrade('免费版账号仅支持 1 次 AI 生成题目，开通 Premium 即可无限次 AI 生成专项特训。');
      return;
    }
    final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
    final section = widget.section;
    var selectedDifficulty = ExamDifficulty.standard;
    Timer? elapsedTimer;
    AiGenerationCancelToken? activeToken;
    var elapsedSec = 0;
    bool continuedInBackground = false;
    bool markedDialogOpen = false;
    CelstPaper? completedPaper;
    var completedJobId = '';
    String? proError;

    void cancelGen({bool clear = true}) {
      elapsedTimer?.cancel();
      elapsedTimer = null;
      final tok = activeToken;
      activeToken = null;
      if (tok != null) {
        final jid = tok.backendJobId ?? '';
        tok.cancel();
        if (identical(_cancelToken, tok)) _cancelToken = null;
        if (completedPaper == null && jid.isNotEmpty) {
          widget.backgroundJobManager?.untrackCancelledJob(jid);
        }
      }
      if (clear && mounted && (_generating || _aiProgress != null)) {
        setState(() {
          _generating = false;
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
            final prog = _aiProgress;
            final descStyle =
                IosText.caption1(color: p.textBody).copyWith(height: 1.45);
            final scaledLineHeight =
                MediaQuery.textScalerOf(ctx).scale(descStyle.fontSize!) *
                    (descStyle.height ?? 1.45);
            final descBoxHeight = (scaledLineHeight * 2).ceilToDouble() + 18.0;

            final hint = switch (section) {
              ExamSection.partA => '将自动抓取高清真视频片段，生成专属朗读短文与配音',
              ExamSection.partB => '将生成专属情景对话、三问追问链与五答听力音频',
              _ => '将生成专属记叙文故事、关键词梗概与复述范文配音',
            };

            return PopScope<Object?>(
              canPop: !_generating,
              child: CelstAlertDialog(
                maxWidth: 390,
                material: GlassMaterial.modal,
                scrollable: false,
                title: Text(
                  'AI 生成 ${section.shortLabel} 专项',
                  style: IosText.headline(color: p.label),
                ),
                content: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (!_generating) ...[
                      DifficultySpectrumBar(
                        value: selectedDifficulty,
                        enabled: !_generating,
                        onChanged: (d) {
                          if (ctx.mounted) setDlg(() => selectedDifficulty = d);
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
                          textAlign: TextAlign.left,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: descStyle,
                        ),
                      ),
                      const SizedBox(height: IosSpacing.s12),
                      Text(
                        hint,
                        textAlign: TextAlign.center,
                        style: IosText.caption1(color: p.secondaryLabel),
                      ),
                    ],
                    if (_generating || prog != null) ...[
                      if (!_generating) const SizedBox(height: 14),
                      AiGenerationProgressView(
                        progress: prog ??
                            AiGenerationProgress.initial(
                              engineLabel: svc.config.hasBackendServer
                                  ? '云端实时进度'
                                  : 'AI 出题',
                              section: section,
                            ),
                        elapsedSecOverride: _generating ? elapsedSec : null,
                        onBackgroundContinue: (_generating &&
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
                                  if (identical(_cancelToken, tok)) {
                                    _cancelToken = null;
                                  }
                                }
                                if (mounted) {
                                  setState(() {
                                    _generating = false;
                                    _aiProgress = null;
                                    _setStatusMessage('已转入后台生成');
                                  });
                                }
                                widget.backgroundJobManager!
                                    .markBackgroundContinued();
                                unawaited(widget.authController?.refreshMe());
                                if (ctx.mounted) Navigator.pop(ctx);
                                CelstToast.show(context, '已转入后台生成，完成后将自动通知并可进入练习');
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
                      cancelGen(clear: true);
                      if (ctx.mounted) Navigator.pop(ctx);
                    },
                  ),
                  CelstAlertAction(
                    label: Text(
                      _generating
                          ? '生成中...'
                          : (prog?.failed == true ? '重新生成' : '立即生成'),
                    ),
                    isDefault: true,
                    onPressed: _generating
                        ? null
                        : () async {
                            unawaited(requestLocalNotificationPermission());
                            final token = AiGenerationCancelToken();
                            token.onBackendJobId((jid) {
                              widget.backgroundJobManager?.trackStartedJob(
                                jobId: jid,
                                section: examSectionKey(section),
                                difficulty: selectedDifficulty.code,
                              );
                            });
                            final seq = ++_genSeq;
                            activeToken = token;
                            _cancelToken = token;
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
                                    _genSeq != seq ||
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
                              _generating = true;
                              _aiProgress = AiGenerationProgress.initial(
                                engineLabel: svc.config.hasBackendServer
                                    ? '云端实时进度'
                                    : 'AI 出题',
                                section: section,
                              );
                            });
                            if (ctx.mounted) setDlg(() {});
                            try {
                              final paper = await svc.generatePaper(
                                difficulty: selectedDifficulty,
                                section: section,
                                cancelToken: token,
                                onProgress: (nextProg) {
                                  if (token.isCancelled ||
                                      _genSeq != seq ||
                                      !mounted) {
                                    return;
                                  }
                                  setState(() => _aiProgress = nextProg);
                                  if (ctx.mounted) setDlg(() {});
                                },
                              );
                              if (token.isCancelled ||
                                  _genSeq != seq ||
                                  !mounted) {
                                return;
                              }
                              widget.sessionGeneratedAiPaperIds.add(paper.id);
                              widget.paperCache[paper.id] = paper;
                              widget.onAiSectionPaperGenerated?.call(paper);
                              completedPaper = paper;
                              completedJobId = token.backendJobId ?? '';
                              elapsedTimer?.cancel();
                              elapsedTimer = null;
                              if (identical(activeToken, token)) {
                                activeToken = null;
                              }
                              if (identical(_cancelToken, token)) {
                                _cancelToken = null;
                              }
                              final entry = OnlinePaperEntry(
                                id: paper.id,
                                title: paper.title,
                                url: 'local://${paper.id}',
                                topic:
                                    'AI ${section.shortLabel} · ${selectedDifficulty.label}',
                                category: 'ai',
                              );
                              widget.onAiEntryAdded?.call(entry);
                              setState(() {
                                _generating = false;
                                _aiProgress = null;
                                _localAiEntries = [
                                  entry,
                                  ..._localAiEntries
                                      .where((e) => e.id != entry.id),
                                ];
                                _selectedPaperId = entry.id;
                                _selectedYear = 'all';
                                _setStatusMessage('已生成专项：${paper.title}');
                              });
                              unawaited(widget.authController?.refreshMe());
                              if (ctx.mounted) Navigator.pop(ctx);
                            } on AiGenerationCancelledException {
                              return;
                            } on AiProRequiredException catch (e) {
                              if (token.isCancelled ||
                                  _genSeq != seq ||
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
                                proError = e.message;
                              }
                              unawaited(widget.authController?.refreshMe());
                              setState(() {
                                _generating = false;
                                _aiProgress = null;
                              });
                              if (ctx.mounted) Navigator.pop(ctx);
                              if (isSparkDenied && mounted) {
                                CelstToast.show(context, e.message);
                              }
                            } catch (e) {
                              if (token.isCancelled ||
                                  _genSeq != seq ||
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
                                statusMessage: '专项生成失败：$errMsg',
                                extraState: () {
                                  _generating = false;
                                  _aiProgress = (prev ??
                                          AiGenerationProgress.initial(
                                            engineLabel:
                                                svc.config.hasBackendServer
                                                    ? '云端实时进度'
                                                    : 'AI 出题',
                                            section: section,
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
                              if (identical(_cancelToken, token)) {
                                _cancelToken = null;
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
        cancelGen(clear: true);
      }
      final finished = completedPaper;
      if (finished != null && mounted) {
        widget.backgroundJobManager?.recordCompletedPaper(
          paper: finished,
          section: examSectionKey(section),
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
    if (proError != null && mounted) {
      await _promptUpgrade(proError!);
      return;
    }
    final finishedPaper = completedPaper;
    if (finishedPaper != null && mounted && widget.handleReadyPaperPrompt) {
      final enter = await showAiPaperReadyDialog(
        context,
        paper: finishedPaper,
        section: section,
      );
      if (enter == true && mounted) {
        unlockAudioOnUserGesture();
        if (widget.onStartTrainingAsync != null) {
          await widget.onStartTrainingAsync!(finishedPaper, section);
        } else {
          widget.onStartTraining(finishedPaper, section);
        }
      }
    }
  }

  Widget _buildYearFilterChips() {
    final aiCount = _localAiEntries.length;
    final items = <CelstChipItem>[
      CelstChipItem(id: 'all', label: '全部 (${_allEntries.length})'),
      if (aiCount > 0) CelstChipItem(id: 'ai', label: 'AI 专项 ($aiCount)'),
      ..._availableYears.map((y) => CelstChipItem(id: '$y', label: '$y')),
    ];
    return CelstChipStrip(
      items: items,
      selectedId: _selectedYear,
      horizontalPadding: IosSpacing.s16,
      compact: true,
      onSelected: (k) => setState(() => _selectedYear = k),
    );
  }

  Widget _buildActionPanel(CelstPalette p, {required bool desktop}) {
    final selected = _selectedEntry;
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: EdgeInsets.all(desktop ? 18 : 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            width: double.infinity,
            height: IosSpacing.s44,
            child: PressableScale(
              enabled: selected != null && !_loadingPaper && !_generating,
              child: ElevatedButton.icon(
                onPressed: (selected == null || _loadingPaper || _generating)
                    ? null
                    : () => _startEntry(selected),
                icon: const Icon(Icons.play_arrow_rounded, size: 19),
                label: CelstOpticalText('开始${widget.section.shortLabel}特训'),
              ),
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            width: double.infinity,
            height: IosSpacing.s44,
            child: PressableScale(
              enabled: !_loadingPaper && !_generating,
              child: OutlinedButton.icon(
                onPressed: (_loadingPaper || _generating)
                    ? null
                    : _openAiSectionDialog,
                icon: const Icon(Icons.auto_awesome_rounded, size: 17),
                label: CelstOpticalText('AI 生成 ${widget.section.shortLabel} 专项'),
              ),
            ),
          ),
          if (_statusMessage != null) ...[
            const SizedBox(height: 10),
            Text(
              _statusMessage!,
              style: IosText.caption1(color: p.accentDark)
                  .copyWith(fontWeight: FontWeight.w600),
            ),
          ],
          if (_loadingPaper) ...[
            const SizedBox(height: 10),
            LinearProgressIndicator(color: p.accent),
          ],
        ],
      ),
    );
  }

  Widget _buildPaperSliceList(CelstPalette p, {bool desktop = false}) {
    final entries = _filteredEntries;
    final meta = _metaForSection(widget.section, p);
    final selected = _selectedEntry;
    const stepHeight = SectionTrainingDetailPage.sliceRowHeight +
        SectionTrainingDetailPage.sliceDividerHeight;
    final listHeight = entries.isEmpty
        ? 0.0
        : math.min(
            entries.length * stepHeight,
            SectionTrainingDetailPage.maxVisibleRows * stepHeight,
          );

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.only(top: IosSpacing.s16, bottom: IosSpacing.s8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s16),
            child: Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              spacing: 10,
              runSpacing: 8,
              children: [
                Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        '${widget.section.shortLabel} 专项题库',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: p.label),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 2,
                      ),
                      decoration: BoxDecoration(
                        color: meta.color.withValues(alpha: 0.14),
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                      ),
                      child: Text(
                        '共 ${entries.length} 题',
                        maxLines: 1,
                        style: IosText.caption2(color: meta.color).copyWith(
                          fontWeight: FontWeight.w700,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                    ),
                  ],
                ),
                if (desktop)
                  Wrap(
                    spacing: 10,
                    runSpacing: 8,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      PressableScale(
                        enabled: !_loadingPaper && !_generating,
                        child: OutlinedButton.icon(
                          onPressed: (_loadingPaper || _generating)
                              ? null
                              : _openAiSectionDialog,
                          icon: const Icon(Icons.auto_awesome_rounded, size: 17),
                          label: CelstOpticalText(
                            'AI 生成 ${widget.section.shortLabel} 专项',
                          ),
                        ),
                      ),
                      SizedBox(
                        height: IosSpacing.s44,
                        child: PressableScale(
                          enabled: selected != null &&
                              !_loadingPaper &&
                              !_generating,
                          child: ElevatedButton.icon(
                            onPressed: (selected == null ||
                                    _loadingPaper ||
                                    _generating)
                                ? null
                                : () => _startEntry(selected),
                            icon: const Icon(Icons.play_arrow_rounded, size: 19),
                            label: CelstOpticalText(
                              '开始${widget.section.shortLabel}特训',
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
              ],
            ),
          ),
          if (desktop && _statusMessage != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(
                IosSpacing.s16,
                8,
                IosSpacing.s16,
                0,
              ),
              child: Text(
                _statusMessage!,
                style: IosText.caption1(color: p.accentDark)
                    .copyWith(fontWeight: FontWeight.w600),
              ),
            ),
          const SizedBox(height: 8),
          _buildYearFilterChips(),
          const SizedBox(height: 8),
          if (_loadingCatalog && entries.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 32),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (entries.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 28, horizontal: 16),
              child: Text(
                '当前筛选暂无题目',
                textAlign: TextAlign.center,
                style: IosText.footnote(color: p.secondaryLabel),
              ),
            )
          else
            SizedBox(
              key: SectionTrainingDetailPage.sliceListKey,
              height: listHeight,
              child: ListView.separated(
                padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s12),
                physics: const BouncingScrollPhysics(),
                itemCount: entries.length,
                separatorBuilder: (_, __) => Divider(
                  height: SectionTrainingDetailPage.sliceDividerHeight,
                  thickness: SectionTrainingDetailPage.sliceDividerHeight,
                  color: p.separator,
                ),
                itemBuilder: (_, idx) =>
                    _buildSliceRow(entries[idx], meta, p),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildSliceRow(
    OnlinePaperEntry entry,
    _SectionMeta meta,
    CelstPalette p,
  ) {
    final isAi = entry.url.startsWith('local://');
    final locked = _isLocked(entry);
    final selected = _selectedEntry?.id == entry.id;
    final badge = isAi ? 'AI' : (entry.year != null ? '${entry.year}' : '真题');
    final suffix = switch (widget.section) {
      ExamSection.partA => 'Part A 朗读',
      ExamSection.partB => 'Part B 角色扮演',
      _ => 'Part C 复述',
    };

    return SizedBox(
      height: SectionTrainingDetailPage.sliceRowHeight,
      child: Material(
        color: selected
            ? meta.color.withValues(alpha: p.isDark ? 0.16 : 0.08)
            : Colors.transparent,
        borderRadius: BorderRadius.circular(IosRadius.sm),
        child: InkWell(
          borderRadius: BorderRadius.circular(IosRadius.sm),
          onTap: () {
            if (locked) {
              unawaited(_startEntry(entry));
              return;
            }
            setState(() => _selectedPaperId = entry.id);
          },
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10),
            child: Row(
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 7,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: isAi
                        ? p.accentSoft
                        : meta.color.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                  ),
                  child: Text(
                    badge,
                    style: IosText.caption2(
                      color: isAi ? p.accentDark : meta.color,
                    ).copyWith(
                      fontWeight: FontWeight.w700,
                      fontFeatures: IosText.tabular,
                    ),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        entry.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.footnote(
                          color: locked ? p.secondaryLabel : p.label,
                        ).copyWith(
                          fontWeight:
                              selected ? FontWeight.w600 : FontWeight.w500,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        '${entry.topic?.isNotEmpty == true ? '${entry.topic} · ' : ''}$suffix',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.caption2(color: p.secondaryLabel),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                if (locked)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 7,
                      vertical: 2,
                    ),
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
                        Text(
                          'Premium',
                          style: IosText.caption2(color: p.orangeText)
                              .copyWith(fontWeight: FontWeight.w700),
                        ),
                      ],
                    ),
                  )
                else
                  IconButton(
                    tooltip: '开始练习',
                    onPressed: (_loadingPaper || _generating)
                        ? null
                        : () => _startEntry(entry),
                    icon: Icon(
                      Icons.play_circle_outline_rounded,
                      size: 22,
                      color: selected ? meta.color : p.accent,
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildMoreOnlineResourcesSection(CelstPalette p, {bool desktop = false}) {
    final items = _onlineBankEntries;
    if (!_loadingOnlineBank && items.isEmpty && _onlineBankApiBase.isEmpty) {
      return const SizedBox.shrink();
    }
    final disableAnim = MediaQuery.disableAnimationsOf(context);
    final cols = desktop ? 4 : 2;
    final rows = <Widget>[];
    for (var i = 0; i < items.length; i += cols) {
      final slice = items.skip(i).take(cols).toList();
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
                      ? _buildOnlineResourceCard(p, slice[c])
                      : const SizedBox.shrink(),
                ),
              ],
            ],
          ),
        ),
      );
    }
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '更多在线资源',
                  style: IosText.headline(color: p.label),
                ),
              ),
              CelstRefreshPillButton(
                buttonKey: const Key('section-online-bank-refresh-button'),
                spinnerKey: const Key('section-online-bank-refresh-spinner'),
                progressRingKey: const Key('section-online-bank-refresh-ring'),
                label: '换一批',
                loading: _loadingOnlineBank,
                turns: _onlineBankRefreshTurns,
                onTap: () => unawaited(_loadOnlineBank(fromUserTap: true)),
                onSpinEnd: () {
                  if (_loadingOnlineBank && mounted) {
                    setState(() => _onlineBankRefreshTurns += 1.0);
                  }
                },
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s12),
          if (_loadingOnlineBank && items.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 24),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (items.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: IosSpacing.s16),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    '在线资源暂未加载',
                    style: IosText.subheadline(color: p.secondaryLabel),
                  ),
                  const SizedBox(height: IosSpacing.s12),
                  GlassButton(
                    key: const Key('section-online-bank-retry-button'),
                    variant: GlassButtonVariant.glass,
                    size: GlassButtonSize.medium,
                    onPressed: () =>
                        unawaited(_loadOnlineBank(fromUserTap: true)),
                    child: const Text('重新加载'),
                  ),
                ],
              ),
            )
          else
            AnimatedOpacity(
              opacity: _loadingOnlineBank ? 0.56 : 1.0,
              duration: disableAnim
                  ? Duration.zero
                  : const Duration(milliseconds: 180),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: rows,
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildOnlineResourceCard(CelstPalette p, OnlinePaperEntry entry) {
    final rawBadge = (entry.sourceLabel ?? '在线资源').trim();
    final badge = rawBadge.toLowerCase() == 'gradient_fallback'
        ? 'AI 模拟卷'
        : (rawBadge.isEmpty ? '在线资源' : rawBadge);
    final m = RegExp(r'^(\d{4})-(\d{2})-(\d{2})').firstMatch((entry.createdAt ?? '').trim());
    final dateLabel = m != null ? '${m.group(1)}.${m.group(2)}.${m.group(3)}' : '';
    return GestureDetector(
      onTap: (_loadingPaper || _generating)
          ? null
          : () => _confirmAndStartOnlineResource(entry),
      child: SizedBox(
        height: 112,
        child: GlassSurface(
          backdrop: false,
          shape: CelstShape.squircle(
            IosRadius.md,
            side: BorderSide(color: p.borderSubtle, width: 0.6),
          ),
          padding: const EdgeInsets.all(12),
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
                style: IosText.subheadline(color: p.label).copyWith(
                  fontWeight: FontWeight.w600,
                  height: 1.28,
                ),
              ),
              if (dateLabel.isNotEmpty)
                Text(
                  '制作于$dateLabel',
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

  Widget _buildBackgroundJobsBanner(CelstPalette p) {
    final mgr = widget.backgroundJobManager;
    if (mgr == null) return const SizedBox.shrink();
    return AnimatedBuilder(
      animation: mgr,
      builder: (ctx, _) {
        final jobs = mgr.activeJobs;
        if (jobs.isEmpty) return const SizedBox.shrink();
        final job = jobs.first;
        return Padding(
          padding: const EdgeInsets.only(bottom: IosSpacing.s16),
          child: GlassSurface(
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
                    value: job.isQueued
                        ? null
                        : (job.progress / 100.0).clamp(0.08, 1.0),
                    strokeWidth: 2.6,
                    strokeCap: StrokeCap.round,
                    backgroundColor: p.fill,
                    color: job.isQueued ? p.orange : p.accent,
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
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final meta = _metaForSection(widget.section, p);
    final safeTop = MediaQuery.paddingOf(context).top;
    final safeBottom = MediaQuery.paddingOf(context).bottom;

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Stack(
        children: [
          Column(
            children: [
              GlassSurface(
                material: GlassMaterial.chrome,
                shape: const RoundedRectangleBorder(),
                elevated: false,
                padding: EdgeInsets.fromLTRB(8, safeTop + 6, 12, 8),
                child: SizedBox(
                  height: IosSpacing.s44,
                  child: Row(
                    children: [
                      SizedBox(
                        width: IosSpacing.s44,
                        height: IosSpacing.s44,
                        child: IconButton(
                          tooltip: '返回',
                          onPressed: () => Navigator.of(context).maybePop(),
                          icon: Icon(
                            Icons.arrow_back_ios_new_rounded,
                            size: 19,
                            color: p.accent,
                          ),
                        ),
                      ),
                      Expanded(
                        child: Text(
                          meta.title,
                          textAlign: TextAlign.center,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.headline(color: p.label),
                        ),
                      ),
                      const SizedBox(width: IosSpacing.s44),
                    ],
                  ),
                ),
              ),
              Expanded(
                child: ScrollConfiguration(
                  behavior:
                      ScrollConfiguration.of(context).copyWith(scrollbars: false),
                  child: SingleChildScrollView(
                    physics: const BouncingScrollPhysics(),
                    padding: EdgeInsets.fromLTRB(
                      desktop ? 24 : 16,
                      16,
                      desktop ? 24 : 16,
                      safeBottom + 28,
                    ),
                    child: Align(
                      alignment: Alignment.topCenter,
                      child: ConstrainedBox(
                        constraints: BoxConstraints(
                          maxWidth: desktop ? kDesktopMaxWidth : 520.0,
                        ),
                        child: desktop
                            ? Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  _buildBackgroundJobsBanner(p),
                                  _buildPaperSliceList(p, desktop: true),
                                  const SizedBox(height: IosSpacing.s16),
                                  _buildMoreOnlineResourcesSection(p, desktop: true),
                                ],
                              )
                            : Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  _buildBackgroundJobsBanner(p),
                                  _buildActionPanel(p, desktop: false),
                                  const SizedBox(height: 12),
                                  _buildPaperSliceList(p),
                                  const SizedBox(height: 12),
                                  _buildMoreOnlineResourcesSection(p),
                                ],
                              ),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          if (_loadingPaper)
            Positioned.fill(
              child: ColoredBox(
                color: Colors.black.withValues(alpha: 0.28),
                child: const Center(
                  child: CircularProgressIndicator(),
                ),
              ),
            ),
        ],
      ),
    );
  }
}
