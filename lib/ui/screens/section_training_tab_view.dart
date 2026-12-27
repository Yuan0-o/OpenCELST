import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../../core/papers/paper_repository.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/ai_generation_progress_view.dart';
import '../widgets/difficulty_spectrum_bar.dart';
import '../widgets/pro_redeem_dialog.dart';
import '../widgets/tab_hero_card.dart';

/// Section Training (板块特训) tab:
/// - Slices all 48 built-in real papers into Part A / Part B / Part C
/// - Supports AI generation for each individual section with real video clips for Part A
/// - Respects Pro access rules and daily quotas
class SectionTrainingTabView extends StatefulWidget {
  final ScrollController? scrollController;
  final List<OnlinePaperEntry> catalogPapers;
  final Map<String, CelstPaper> paperCache;
  final Set<String> sessionGeneratedAiPaperIds;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final XfKeyPool keyPool;
  final AuthController? authController;
  final ExamSection initialSection;
  final ValueChanged<ExamSection>? onSectionChanged;
  final void Function(CelstPaper paper, ExamSection section) onStartTraining;
  final bool Function(OnlinePaperEntry entry)? isPaperLocked;
  final void Function(CelstPaper paper)? onAiSectionPaperGenerated;

  const SectionTrainingTabView({
    super.key,
    this.scrollController,
    required this.catalogPapers,
    required this.paperCache,
    required this.sessionGeneratedAiPaperIds,
    required this.paperRepository,
    this.aiPaperService,
    required this.keyPool,
    this.authController,
    this.initialSection = ExamSection.partA,
    this.onSectionChanged,
    required this.onStartTraining,
    this.isPaperLocked,
    this.onAiSectionPaperGenerated,
  });

  @override
  State<SectionTrainingTabView> createState() => _SectionTrainingTabViewState();
}

class _SectionTrainingTabViewState extends State<SectionTrainingTabView> {
  static final math.Random _rng = math.Random();

  late ExamSection _activeSection;
  String _selectedYear = 'all';
  String? _selectedPaperId;
  bool _loadingPaper = false;
  bool _generating = false;
  String? _statusMessage;
  AiGenerationProgress? _aiProgress;
  AiGenerationCancelToken? _cancelToken;
  int _genSeq = 0;

  // Generated single-section AI items scoped per section
  final Map<ExamSection, List<OnlinePaperEntry>> _sectionAiEntries = {
    ExamSection.partA: <OnlinePaperEntry>[],
    ExamSection.partB: <OnlinePaperEntry>[],
    ExamSection.partC: <OnlinePaperEntry>[],
  };

  @override
  void initState() {
    super.initState();
    _activeSection = widget.initialSection.isSectionTraining
        ? widget.initialSection
        : ExamSection.partA;
    _ensureDefaultSelection();
  }

  @override
  void didUpdateWidget(covariant SectionTrainingTabView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.initialSection != oldWidget.initialSection &&
        widget.initialSection.isSectionTraining) {
      _activeSection = widget.initialSection;
    }
    if (_selectedPaperId == null && widget.catalogPapers.isNotEmpty) {
      _ensureDefaultSelection();
    }
  }

  @override
  void dispose() {
    _cancelToken?.cancel();
    _cancelToken = null;
    super.dispose();
  }

  bool _isLocked(OnlinePaperEntry entry) =>
      widget.isPaperLocked?.call(entry) == true;

  List<OnlinePaperEntry> get _allEntriesForSection {
    final aiList = _sectionAiEntries[_activeSection] ?? const [];
    final aiIds = aiList.map((e) => e.id).toSet();
    final base = widget.catalogPapers.where((e) => !aiIds.contains(e.id));
    return [...aiList, ...base];
  }

  List<int> get _availableYears {
    final years = <int>{};
    for (final e in widget.catalogPapers) {
      if (e.year != null && e.year! > 2000) years.add(e.year!);
    }
    return years.toList()..sort((a, b) => b.compareTo(a));
  }

  List<OnlinePaperEntry> get _filteredEntries {
    final all = _allEntriesForSection;
    if (_selectedYear == 'all') return all;
    if (_selectedYear == 'ai') {
      return all.where((e) => e.url.startsWith('local://')).toList();
    }
    final y = int.tryParse(_selectedYear);
    if (y == null) return all;
    return all.where((e) => e.year == y).toList();
  }

  void _ensureDefaultSelection() {
    final all = _allEntriesForSection;
    if (all.isEmpty) return;
    final unlocked = all.where((e) => !_isLocked(e)).toList();
    _selectedPaperId = (unlocked.isNotEmpty ? unlocked.first : all.first).id;
  }

  OnlinePaperEntry? get _selectedEntry {
    final all = _allEntriesForSection;
    if (all.isEmpty) return null;
    for (final e in all) {
      if (e.id == _selectedPaperId) return e;
    }
    return all.first;
  }

  Future<void> _promptUpgrade(String reason) async {
    final auth = widget.authController;
    if (auth == null || !mounted) return;
    await showProRedeemDialog(context, auth, reasonMessage: reason);
  }

  Future<void> _startEntry(OnlinePaperEntry entry) async {
    if (_loadingPaper || _generating) return;
    if (_isLocked(entry)) {
      await _promptUpgrade(
        '非 Pro 账号仅可使用 2026 年 A/B 两套真题与 1 套 AI 生成题目，升级 Pro 解锁全部 48 套历年真题专项特训。',
      );
      return;
    }
    final user = widget.authController?.user;
    if (user != null && !user.isProActive && !user.hasDailyExamRemaining) {
      await _promptUpgrade(
        '非 Pro 账号每天最多进行 2 次模考或特训，今日次数已用完，升级 Pro 享无限次练习。',
      );
      return;
    }

    setState(() {
      _loadingPaper = true;
      _selectedPaperId = entry.id;
      _statusMessage = '正在加载${_activeSection.shortLabel}特训内容...';
    });

    try {
      CelstPaper? paper = widget.paperCache[entry.id];
      if (paper == null) {
        paper = await widget.paperRepository.downloadOnlinePaper(entry);
        widget.paperCache[entry.id] = paper;
      }
      if (!mounted) return;
      unlockAudioOnUserGesture();
      setState(() => _statusMessage = null);
      widget.onStartTraining(paper, _activeSection);
    } catch (_) {
      if (!mounted) return;
      setState(() => _statusMessage = '加载题目失败，请稍后重试');
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
  }

  Future<void> _startRandomEntry() async {
    final pool = _filteredEntries.where((e) => !_isLocked(e)).toList();
    if (pool.isEmpty) {
      await _promptUpgrade('当前筛选下暂无免费可用题目，升级 Pro 解锁全部 48 套历年真题专项特训。');
      return;
    }
    final pick = pool[_rng.nextInt(pool.length)];
    await _startEntry(pick);
  }

  Future<void> _openAiSectionDialog() async {
    final user = widget.authController?.user;
    if (user != null && !user.canGenerateAiPaper) {
      await _promptUpgrade('非 Pro 账号仅支持 1 次 AI 生成题目，升级 Pro 即可无限次 AI 生成专项特训。');
      return;
    }
    final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
    final section = _activeSection;
    var selectedDifficulty = ExamDifficulty.standard;
    Timer? elapsedTimer;
    AiGenerationCancelToken? activeToken;
    var elapsedSec = 0;
    String? proError;

    void cancelGen({bool clear = true}) {
      elapsedTimer?.cancel();
      elapsedTimer = null;
      final tok = activeToken;
      activeToken = null;
      if (tok != null) {
        tok.cancel();
        if (identical(_cancelToken, tok)) _cancelToken = null;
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
                            ),
                        elapsedSecOverride: _generating ? elapsedSec : null,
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
                            final token = AiGenerationCancelToken();
                            final seq = ++_genSeq;
                            activeToken = token;
                            _cancelToken = token;
                            final startedAt = DateTime.now();
                            elapsedSec = 0;
                            elapsedTimer?.cancel();
                            elapsedTimer = Timer.periodic(
                              const Duration(seconds: 1),
                              (_) {
                                if (token.isCancelled || _genSeq != seq || !mounted) {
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
                              );
                            });
                            if (ctx.mounted) setDlg(() {});
                            try {
                              final paper = await svc.generatePaper(
                                difficulty: selectedDifficulty,
                                section: section,
                                cancelToken: token,
                                onProgress: (nextProg) {
                                  if (token.isCancelled || _genSeq != seq || !mounted) {
                                    return;
                                  }
                                  setState(() => _aiProgress = nextProg);
                                  if (ctx.mounted) setDlg(() {});
                                },
                              );
                              if (token.isCancelled || _genSeq != seq || !mounted) {
                                return;
                              }
                              widget.sessionGeneratedAiPaperIds.add(paper.id);
                              widget.paperCache[paper.id] = paper;
                              widget.onAiSectionPaperGenerated?.call(paper);
                              final entry = OnlinePaperEntry(
                                id: paper.id,
                                title: paper.title,
                                url: 'local://${paper.id}',
                                topic: 'AI ${section.shortLabel} · ${selectedDifficulty.label}',
                                category: 'ai',
                              );
                              setState(() {
                                _generating = false;
                                _aiProgress = null;
                                _sectionAiEntries[section] = [
                                  entry,
                                  ...(_sectionAiEntries[section] ?? const [])
                                      .where((e) => e.id != entry.id),
                                ];
                                _selectedPaperId = entry.id;
                                _selectedYear = 'all';
                                _statusMessage = '已生成专项：${paper.title}';
                              });
                              unawaited(widget.authController?.refreshMe());
                              if (ctx.mounted) Navigator.pop(ctx);
                            } on AiGenerationCancelledException {
                              return;
                            } on AiProRequiredException catch (e) {
                              if (token.isCancelled || _genSeq != seq || !mounted) {
                                return;
                              }
                              proError = e.message;
                              setState(() {
                                _generating = false;
                                _aiProgress = null;
                              });
                              if (ctx.mounted) Navigator.pop(ctx);
                            } catch (e) {
                              if (token.isCancelled || _genSeq != seq || !mounted) {
                                return;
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
                              setState(() {
                                _generating = false;
                                _aiProgress = (prev ??
                                        AiGenerationProgress.initial(
                                          engineLabel: 'AI 出题',
                                        ))
                                    .copyWith(
                                  failed: true,
                                  stageLabel: '生成失败',
                                  errorMessage: errMsg,
                                  elapsedSec: elapsedSec,
                                );
                                _statusMessage = '专项生成失败，请稍后重试';
                              });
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
      cancelGen(clear: true);
    }
    if (proError != null && mounted) {
      await _promptUpgrade(proError!);
    }
  }

  _SectionMeta _metaFor(ExamSection sec, CelstPalette p) => switch (sec) {
        ExamSection.partA => _SectionMeta(
            section: sec,
            icon: Icons.record_voice_over_rounded,
            color: p.green,
            title: 'Part A · 模仿朗读特训',
            shortDesc: '20 分 · 视频跟读、音素纠音与语速节奏训练',
            detailTips: '内置 48 套真题 Part A 视频朗读片段，AI 专项自动抓取高清真视频并合成配音。',
          ),
        ExamSection.partB => _SectionMeta(
            section: sec,
            icon: Icons.forum_rounded,
            color: p.indigo,
            title: 'Part B · 角色扮演特训',
            shortDesc: '16 分 · 三问句型专项与五答快速反应训练',
            detailTips: '拆分真题情景对话与三问五答音频，聚焦链式追问与关键细节提取。',
          ),
        _ => _SectionMeta(
            section: ExamSection.partC,
            icon: Icons.auto_stories_rounded,
            color: p.orange,
            title: 'Part C · 故事复述特训',
            shortDesc: '24 分 · 要点抓取、笔记速记与连贯复述训练',
            detailTips: '聚焦 120 秒独白转述，训练时间顺序梳理与核心踩分点覆盖率。',
          ),
      };

  Widget _buildSectionSelectorCards(CelstPalette p, {required bool compact}) {
    const sections = [ExamSection.partA, ExamSection.partB, ExamSection.partC];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < sections.length; i++) ...[
          Builder(
            builder: (_) {
              final meta = _metaFor(sections[i], p);
              final selected = _activeSection == meta.section;
              return PressableScale(
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () {
                    triggerIosHaptic(selection: true);
                    setState(() {
                      _activeSection = meta.section;
                      _selectedYear = 'all';
                      _statusMessage = null;
                      _ensureDefaultSelection();
                    });
                    widget.onSectionChanged?.call(meta.section);
                  },
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 200),
                    curve: Curves.easeOutCubic,
                    padding: EdgeInsets.all(compact ? 12 : 14),
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.md,
                      color: selected
                          ? meta.color.withValues(alpha: p.isDark ? 0.20 : 0.10)
                          : p.secondaryGroupedBg.withValues(
                              alpha: p.isDark ? 0.72 : 0.85,
                            ),
                      side: BorderSide(
                        color: selected ? meta.color : p.borderSubtle,
                        width: selected ? 1.2 : 0.6,
                      ),
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 38,
                          height: 38,
                          alignment: Alignment.center,
                          decoration: CelstShape.squircleDecoration(
                            radius: IosRadius.xs,
                            color: meta.color,
                          ),
                          child: Icon(meta.icon, size: 20, color: Colors.white),
                        ),
                        const SizedBox(width: IosSpacing.s12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                meta.title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.subheadline(color: p.label)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                              const SizedBox(height: 2),
                              Text(
                                meta.shortDesc,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.caption1(color: p.secondaryLabel),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(width: 8),
                        Icon(
                          selected
                              ? Icons.check_circle_rounded
                              : Icons.chevron_right_rounded,
                          size: 20,
                          color: selected ? meta.color : p.tertiaryLabel,
                        ),
                      ],
                    ),
                  ),
                ),
              );
            },
          ),
          if (i < sections.length - 1) const SizedBox(height: 10),
        ],
      ],
    );
  }

  Widget _buildYearFilterChips({double horizontalPadding = IosSpacing.s16}) {
    final aiCount = (_sectionAiEntries[_activeSection] ?? const []).length;
    final items = <CelstChipItem>[
      CelstChipItem(
        id: 'all',
        label: '全部 (${_allEntriesForSection.length})',
      ),
      if (aiCount > 0) CelstChipItem(id: 'ai', label: 'AI 专项 ($aiCount)'),
      ..._availableYears.map((y) => CelstChipItem(id: '$y', label: '$y')),
    ];
    return CelstChipStrip(
      items: items,
      selectedId: _selectedYear,
      horizontalPadding: horizontalPadding,
      compact: true,
      onSelected: (k) => setState(() => _selectedYear = k),
    );
  }

  Widget _buildActionPanel(CelstPalette p, {required bool desktop}) {
    final meta = _metaFor(_activeSection, p);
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
          Text(
            meta.detailTips,
            style: IosText.footnote(color: p.secondaryLabel).copyWith(height: 1.45),
          ),
          const SizedBox(height: IosSpacing.s12),
          Row(
            children: [
              Expanded(
                child: SizedBox(
                  height: IosSpacing.s44,
                  child: PressableScale(
                    enabled: selected != null && !_loadingPaper && !_generating,
                    child: ElevatedButton.icon(
                      onPressed: (selected == null || _loadingPaper || _generating)
                          ? null
                          : () => _startEntry(selected),
                      icon: const Icon(Icons.play_arrow_rounded, size: 19),
                      label: Text(
                        '开始${_activeSection.shortLabel}特训',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.footnote(color: Colors.white)
                            .copyWith(fontWeight: FontWeight.w600),
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              SizedBox(
                height: IosSpacing.s44,
                child: PressableScale(
                  enabled: !_loadingPaper && !_generating,
                  child: OutlinedButton.icon(
                    onPressed: (_loadingPaper || _generating)
                        ? null
                        : _startRandomEntry,
                    icon: const Icon(Icons.shuffle_rounded, size: 17),
                    label: Text(
                      '随机抽题',
                      style: IosText.footnote(color: p.accent)
                          .copyWith(fontWeight: FontWeight.w600),
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: IosSpacing.s44,
            child: PressableScale(
              enabled: !_loadingPaper && !_generating,
              child: OutlinedButton.icon(
                onPressed: (_loadingPaper || _generating)
                    ? null
                    : _openAiSectionDialog,
                icon: const Icon(Icons.auto_awesome_rounded, size: 17),
                label: Text(
                  'AI 生成 ${_activeSection.shortLabel} 专项',
                  style: IosText.footnote(color: p.accent)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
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

  Widget _buildPaperSliceList(CelstPalette p, {required bool desktop}) {
    final entries = _filteredEntries;
    final meta = _metaFor(_activeSection, p);

    return GlassSurface(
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
                  '${_activeSection.shortLabel} 专项题库',
                  style: IosText.headline(color: p.label),
                ),
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(
                    color: meta.color.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                  ),
                  child: Text(
                    '共 ${entries.length} 题',
                    style: IosText.caption2(color: meta.color).copyWith(
                      fontWeight: FontWeight.w700,
                      fontFeatures: IosText.tabular,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          _buildYearFilterChips(horizontalPadding: IosSpacing.s16),
          const SizedBox(height: 8),
          if (entries.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 28, horizontal: 16),
              child: Text(
                '当前筛选暂无题目',
                textAlign: TextAlign.center,
                style: IosText.footnote(color: p.secondaryLabel),
              ),
            )
          else
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s12),
              child: Column(
                children: [
                  for (var i = 0; i < (desktop ? entries.length : math.min(entries.length, 16)); i++) ...[
                    _buildSliceRow(entries[i], meta, p),
                    if (i < (desktop ? entries.length : math.min(entries.length, 16)) - 1)
                      Divider(height: 0.5, thickness: 0.5, color: p.separator),
                  ],
                  if (!desktop && entries.length > 16)
                    Padding(
                      padding: const EdgeInsets.only(top: 10),
                      child: TextButton.icon(
                        onPressed: () => _openMobileSlicePicker(entries, meta),
                        icon: const Icon(Icons.unfold_more_rounded, size: 18),
                        label: Text('查看全部 ${entries.length} 道专项题目'),
                      ),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Future<void> _openMobileSlicePicker(
    List<OnlinePaperEntry> entries,
    _SectionMeta meta,
  ) async {
    final picked = await showCelstSheet<OnlinePaperEntry>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        final h = math.min(540.0, MediaQuery.sizeOf(ctx).height * 0.75);
        return SizedBox(
          height: h,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 12, 8),
                child: Row(
                  children: [
                    Text(
                      '全部 ${_activeSection.shortLabel} 题目 (${entries.length})',
                      style: IosText.headline(color: p.label),
                    ),
                    const Spacer(),
                    IconButton(
                      onPressed: () => Navigator.of(ctx).pop(),
                      icon: Icon(Icons.close_rounded, color: p.secondaryLabel),
                    ),
                  ],
                ),
              ),
              Expanded(
                child: ListView.separated(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
                  itemCount: entries.length,
                  separatorBuilder: (_, __) =>
                      Divider(height: 0.5, thickness: 0.5, color: p.separator),
                  itemBuilder: (_, idx) => _buildSliceRow(
                    entries[idx],
                    meta,
                    p,
                    onCustomTap: () => Navigator.of(ctx).pop(entries[idx]),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
    if (picked != null && mounted) {
      await _startEntry(picked);
    }
  }

  Widget _buildSliceRow(
    OnlinePaperEntry entry,
    _SectionMeta meta,
    CelstPalette p, {
    VoidCallback? onCustomTap,
  }) {
    final isAi = entry.url.startsWith('local://');
    final locked = _isLocked(entry);
    final selected = _selectedEntry?.id == entry.id;
    final badge = isAi ? 'AI' : (entry.year != null ? '${entry.year}' : '真题');
    final suffix = switch (_activeSection) {
      ExamSection.partA => 'Part A 朗读',
      ExamSection.partB => 'Part B 角色扮演',
      _ => 'Part C 复述',
    };

    return Material(
      color: selected
          ? meta.color.withValues(alpha: p.isDark ? 0.16 : 0.08)
          : Colors.transparent,
      borderRadius: BorderRadius.circular(IosRadius.sm),
      child: InkWell(
        borderRadius: BorderRadius.circular(IosRadius.sm),
        onTap: onCustomTap ??
            () {
              if (locked) {
                unawaited(_startEntry(entry));
                return;
              }
              setState(() => _selectedPaperId = entry.id);
            },
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
          child: Row(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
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
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      entry.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.footnote(
                        color: locked ? p.secondaryLabel : p.label,
                      ).copyWith(
                        fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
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
                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                  decoration: BoxDecoration(
                    color: p.orangeBg,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    border: Border.all(color: p.orangeBorder, width: 0.6),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.lock_outline_rounded, size: 11, color: p.orangeText),
                      const SizedBox(width: 2),
                      Text(
                        'Pro',
                        style: IosText.caption2(color: p.orangeText)
                            .copyWith(fontWeight: FontWeight.w700),
                      ),
                    ],
                  ),
                )
              else
                IconButton(
                  tooltip: '直接开始练习',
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
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);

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
                  subtitle: '按题型拆分专项突破，针对薄弱环节高效提分',
                ),
                SizedBox(height: desktop ? 16 : 12),
                if (desktop)
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        flex: 5,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            _buildSectionSelectorCards(p, compact: false),
                            const SizedBox(height: 14),
                            _buildActionPanel(p, desktop: true),
                          ],
                        ),
                      ),
                      const SizedBox(width: IosSpacing.s24),
                      Expanded(
                        flex: 7,
                        child: _buildPaperSliceList(p, desktop: true),
                      ),
                    ],
                  )
                else ...[
                  _buildSectionSelectorCards(p, compact: true),
                  const SizedBox(height: 12),
                  _buildActionPanel(p, desktop: false),
                  const SizedBox(height: 12),
                  _buildPaperSliceList(p, desktop: false),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _SectionMeta {
  final ExamSection section;
  final IconData icon;
  final Color color;
  final String title;
  final String shortDesc;
  final String detailTips;

  const _SectionMeta({
    required this.section,
    required this.icon,
    required this.color,
    required this.title,
    required this.shortDesc,
    required this.detailTips,
  });
}
