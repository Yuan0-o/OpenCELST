import 'dart:async';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/app_version.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/papers/paper_repository.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/ai_generation_progress_view.dart';
import '../widgets/difficulty_spectrum_bar.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/floating_glass_nav_bar.dart';
import '../widgets/tab_hero_card.dart';
import 'placeholder_tab_views.dart';

enum HomeTab { home, sectionTraining, history, account }

class ExamStartConfig {
  final String candidateNo;
  final String candidateName;
  final bool practiceMode;
  final double volume;
  final double recordVolume;
  final CelstPaper paper;

  const ExamStartConfig({
    required this.candidateNo,
    required this.candidateName,
    required this.practiceMode,
    required this.volume,
    this.recordVolume = 0.85,
    required this.paper,
  });

  ExamStartConfig copyWith({double? volume, double? recordVolume}) {
    return ExamStartConfig(
      candidateNo: candidateNo,
      candidateName: candidateName,
      practiceMode: practiceMode,
      volume: volume ?? this.volume,
      recordVolume: recordVolume ?? this.recordVolume,
      paper: paper,
    );
  }
}

/// Minimalist Home & Paper Selection screen.
/// Desktop landscape: balanced widescreen two-column dashboard aligned to kDesktopMaxWidth.
/// Mobile portrait: clean vertical single-column flow with pinned bottom CTA.
class HomeScreen extends StatefulWidget {
  final XfKeyPool keyPool;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final ValueChanged<ExamStartConfig> onEnterSoundCheck;
  final Future<({String name, Uint8List bytes})?> Function()? pickZipFileOverride;

  const HomeScreen({
    super.key,
    required this.keyPool,
    required this.paperRepository,
    this.aiPaperService,
    required this.onEnterSoundCheck,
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
      label: '板块特训',
      icon: Icons.layers_outlined,
      activeIcon: Icons.layers_rounded,
    ),
    FloatingNavItem(
      label: '历史成绩',
      icon: Icons.bar_chart_outlined,
      activeIcon: Icons.bar_chart_rounded,
    ),
    FloatingNavItem(
      label: '账号',
      icon: Icons.person_outline_rounded,
      activeIcon: Icons.person_rounded,
    ),
  ];

  HomeTab _activeTab = HomeTab.home;
  final double _volume = 1.0;
  bool _loadingPaper = false;
  bool _generatingPaper = false;
  String? _statusMessage;
  AiGenerationProgress? _aiProgress;
  AiGenerationCancelToken? _aiCancelToken;
  int _aiGenerationSeq = 0;

  CelstPaper? _selectedPaper;
  final Map<String, CelstPaper> _localPaperCache = {};
  List<OnlinePaperEntry> _onlinePapers = const [];
  OnlinePaperEntry? _selectedOnline;
  String _selectedYear = 'all'; // 'all' | '2025' | '2024' | ...
  bool _userPickedPaper = false;
  final ScrollController _desktopListCtrl = ScrollController();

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

  Widget _buildFilterChips({bool compact = false}) {
    final p = CelstColors.of(context);
    final chips = <(String, String)>[
      ('all', '全部 (${_onlinePapers.length})'),
      ..._availableYears.map((y) => ('$y', '$y')),
    ];
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(
        children: List.generate(chips.length, (i) {
          final (key, label) = chips[i];
          final selected = _selectedYear == key;
          return Padding(
            padding: EdgeInsets.only(right: i < chips.length - 1 ? 6 : 0),
            child: ChoiceChip(
              label: Text(
                label,
                style: TextStyle(
                  fontSize: compact ? 11.5 : 12,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                  color: selected ? p.accentDark : p.textBody,
                ),
              ),
              selected: selected,
              showCheckmark: false,
              visualDensity: VisualDensity.compact,
              selectedColor: p.infoBg,
              backgroundColor: p.surfaceAlt,
              side: BorderSide(
                color: selected ? p.accent : p.borderSubtle,
              ),
              onSelected: (sel) {
                if (sel) setState(() => _selectedYear = key);
              },
            ),
          );
        }),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    _loadOnlinePapers();
  }

  @override
  void dispose() {
    _aiCancelToken?.cancel();
    _aiCancelToken = null;
    _desktopListCtrl.dispose();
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
      if (!_userPickedPaper && _selectedOnline == null && _onlinePapers.isNotEmpty) {
        autoSelect = _onlinePapers.first;
      }
    });
    if (autoSelect != null) {
      await _selectOnlinePaper(autoSelect!, fromUser: false);
    }
  }

  void _addAndSelectLocalPaper(CelstPaper paper, {String? status}) {
    final entry = OnlinePaperEntry(
      id: paper.id,
      title: paper.title,
      url: 'local://${paper.id}',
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
      _statusMessage = status;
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
                  color: p.fill,
                ),
                child: Text(
                  '请确认压缩包按 OpenCELST 格式打包：根目录需包含 manifest.json 以及 audio/ 下的完整音频文件。',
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
      final paper = PaperRepository.importFromZipBytes(
        bytes,
        fileName: fileName,
      );
      if (!mounted) return;
      _addAndSelectLocalPaper(paper, status: '已导入试卷：${paper.title}');
    } on FormatException catch (e) {
      if (!mounted) return;
      setState(() => _statusMessage = '导入失败：${e.message}');
      await _showImportErrorDialog(e.message);
    } catch (_) {
      if (!mounted) return;
      const msg = '文件无法解析，请确认其为按 OpenCELST 格式包装的 .zip 试卷包';
      setState(() => _statusMessage = '导入失败：$msg');
      await _showImportErrorDialog(msg);
    }
  }

  Future<void> _selectOnlinePaper(OnlinePaperEntry entry, {bool fromUser = true}) async {
    if (fromUser) _userPickedPaper = true;
    final cached = _localPaperCache[entry.id];
    if (cached != null) {
      setState(() {
        _selectedPaper = cached;
        _selectedOnline = entry;
        _statusMessage = null;
      });
      return;
    }
    final prevOnline = _selectedOnline;
    setState(() {
      _loadingPaper = true;
      _selectedOnline = entry;
      _statusMessage = fromUser ? '正在加载试卷...' : null;
    });
    try {
      final paper = await widget.paperRepository.downloadOnlinePaper(entry);
      if (!mounted) return;
      _localPaperCache[entry.id] = paper;
      setState(() {
        _selectedPaper = paper;
        _statusMessage = null;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _selectedOnline = prevOnline;
        if (fromUser) {
          _statusMessage = '加载失败，请稍后重试';
        }
      });
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
  }

  Future<void> _openAiGenerateDialog() async {
    final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
    var selectedDifficulty = ExamDifficulty.standard;
    Timer? elapsedTimer;
    AiGenerationCancelToken? activeToken;
    var elapsedSec = 0;

    void cancelActiveGeneration({bool clearState = true}) {
      elapsedTimer?.cancel();
      elapsedTimer = null;
      final token = activeToken;
      activeToken = null;
      if (token != null) {
        token.cancel();
        if (identical(_aiCancelToken, token)) {
          _aiCancelToken = null;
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
            return PopScope<Object?>(
              canPop: !_generatingPaper,
              child: CelstAlertDialog(
                maxWidth: 390,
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
                      const SizedBox(height: 10),
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 8),
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.xs,
                          color: p.fill,
                        ),
                        child: Text(
                          selectedDifficulty.description,
                          textAlign: TextAlign.left,
                          style: IosText.caption1(color: p.textBody)
                              .copyWith(height: 1.4),
                        ),
                      ),
                      const SizedBox(height: 10),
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
                            final token = AiGenerationCancelToken();
                            final seq = ++_aiGenerationSeq;
                            activeToken = token;
                            _aiCancelToken = token;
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
                                elapsedSec += 1;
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
                              setState(() {
                                _generatingPaper = false;
                                _aiProgress = null;
                              });
                              _addAndSelectLocalPaper(paper,
                                  status: '已生成模拟卷：${paper.title}');
                              if (ctx.mounted) Navigator.pop(ctx);
                            } on AiGenerationCancelledException {
                              return;
                            } catch (e) {
                              if (token.isCancelled ||
                                  _aiGenerationSeq != seq ||
                                  !mounted) {
                                return;
                              }
                              final prev = _aiProgress;
                              final errMsg = prev?.errorMessage ??
                                  e
                                      .toString()
                                      .replaceFirst(RegExp(r'^Bad state:\s*'), '');
                              setState(() {
                                _generatingPaper = false;
                                _aiProgress = (prev ??
                                        AiGenerationProgress.initial(
                                          engineLabel: 'AI 出卷',
                                        ))
                                    .copyWith(
                                  failed: true,
                                  stageLabel: '生成失败',
                                  errorMessage: errMsg,
                                  elapsedSec: elapsedSec,
                                );
                                _statusMessage = '生成失败，请稍后重试';
                              });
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
      cancelActiveGeneration(clearState: true);
    }
  }

  void _enterSoundCheck() {
    final paper = _selectedPaper;
    if (paper == null) return;
    unlockAudioOnUserGesture();
    widget.onEnterSoundCheck(
      ExamStartConfig(
        candidateNo: '202600010088',
        candidateName: '考生',
        practiceMode: false,
        volume: _volume,
        recordVolume: 0.85,
        paper: paper,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final (topTitle, topBadge) = switch (_activeTab) {
      HomeTab.home => ('OpenCELST', 'v$kAppVersion'),
      HomeTab.sectionTraining => ('板块特训', '即将上线'),
      HomeTab.history => ('历史成绩', '即将上线'),
      HomeTab.account => ('账号', '即将上线'),
    };

    return Scaffold(
      body: Stack(
        children: [
          Column(
            children: [
              CelstTopBar(
                title: topTitle,
                badge: topBadge,
                activePart: 0,
              ),
              Expanded(
                child: SafeArea(
                  top: false,
                  bottom: false,
                  child: IndexedStack(
                    index: _activeTab.index,
                    children: [
                      desktop ? _buildDesktopBody() : _buildMobileBody(),
                      const SectionTrainingPlaceholderView(),
                      const HistoryScoresPlaceholderView(),
                      const AccountPlaceholderView(),
                    ],
                  ),
                ),
              ),
            ],
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: FloatingGlassNavBar(
              selectedIndex: _activeTab.index,
              items: _navItems,
              onSelected: (index) {
                setState(() => _activeTab = HomeTab.values[index]);
              },
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildHomeHeroCard({required bool desktop, Widget? trailing}) {
    final p = CelstColors.of(context);
    return CelstTabHeroCard(
      leading: Image.asset(
        'assets/brand/logo.png',
        width: desktop ? 32 : 28,
        height: desktop ? 32 : 28,
        fit: BoxFit.contain,
        errorBuilder: (_, __, ___) => Icon(
          Icons.home_rounded,
          size: desktop ? 26 : 24,
          color: p.accent,
        ),
      ),
      title: 'OpenCELST',
      badge: '真题模拟',
      subtitle: '广东省普通高考英语听说模拟',
      trailing: trailing,
    );
  }

  Widget _buildDesktopBody() {
    final p = CelstColors.of(context);
    const items = [
      ('Part A', '模仿朗读', '20分'),
      ('Part B', '角色扮演', '16分'),
      ('Part C', '故事复述', '24分'),
    ];

    return SingleChildScrollView(
      padding: celstTabScrollPadding(context),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _buildHomeHeroCard(
                desktop: true,
                trailing: SizedBox(
                  height: 44,
                  child: PressableScale(
                    enabled: _selectedPaper != null && !_loadingPaper,
                    child: ElevatedButton.icon(
                      onPressed: (_selectedPaper == null || _loadingPaper)
                          ? null
                          : _enterSoundCheck,
                      icon: const Icon(Icons.mic_none_rounded, size: 19),
                      label: const Text(
                        '进入考试',
                        style: TextStyle(
                            fontSize: 15, fontWeight: FontWeight.w600),
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 16),
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    flex: 5,
                    child: GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(
                        IosRadius.lg,
                        side: BorderSide(color: p.borderSubtle, width: 0.7),
                      ),
                      backdrop: false,
                      sheen: false,
                      elevated: false,
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            '考试结构',
                            style: IosText.headline(color: p.label),
                          ),
                          const SizedBox(height: 12),
                          ...List.generate(items.length, (i) {
                            final (code, name, score) = items[i];
                            return Column(
                              children: [
                                Padding(
                                  padding:
                                      const EdgeInsets.symmetric(vertical: 11),
                                  child: Row(
                                    children: [
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                            horizontal: 9, vertical: 4),
                                        decoration: BoxDecoration(
                                          color: p.accentSoft,
                                          borderRadius: BorderRadius.circular(
                                              IosRadius.capsule),
                                        ),
                                        child: Text(
                                          code,
                                          style: IosText.caption1(
                                                  color: p.accentDark)
                                              .copyWith(
                                                  fontWeight: FontWeight.w700),
                                        ),
                                      ),
                                      const SizedBox(width: 14),
                                      Expanded(
                                        child: Text(
                                          name,
                                          style: IosText.subheadline(
                                                  color: p.label)
                                              .copyWith(
                                                  fontWeight: FontWeight.w600),
                                        ),
                                      ),
                                      Text(
                                        score,
                                        style: IosText.subheadline(
                                                color: p.secondaryLabel)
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
                                      color: p.separator),
                              ],
                            );
                          }),
                          const SizedBox(height: 18),
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 12, vertical: 10),
                            decoration: CelstShape.squircleDecoration(
                              radius: IosRadius.sm,
                              color: p.fill,
                            ),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Text(
                                  '卷面 60 分',
                                  style: IosText.footnote(color: p.textBody)
                                      .copyWith(
                                    fontWeight: FontWeight.w600,
                                    fontFeatures: IosText.tabular,
                                  ),
                                ),
                                Text(
                                  '折算 20 分',
                                  style: IosText.footnote(color: p.accentDark)
                                      .copyWith(
                                    fontWeight: FontWeight.w700,
                                    fontFeatures: IosText.tabular,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(width: 24),
                  Expanded(
                    flex: 7,
                    child: GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(
                        IosRadius.lg,
                        side: BorderSide(color: p.borderSubtle, width: 0.7),
                      ),
                      backdrop: false,
                      sheen: false,
                      elevated: false,
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Wrap(
                            alignment: WrapAlignment.spaceBetween,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              Text(
                                '试卷选择',
                                style: IosText.headline(color: p.label),
                              ),
                              Wrap(
                                spacing: 10,
                                runSpacing: 8,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  OutlinedButton.icon(
                                    onPressed:
                                        (_loadingPaper || _generatingPaper)
                                            ? null
                                            : _importZipPaper,
                                    icon: const Icon(Icons.folder_open_rounded,
                                        size: 16),
                                    label: const Text('导入本地试卷',
                                        style: TextStyle(fontSize: 13)),
                                  ),
                                  OutlinedButton.icon(
                                    onPressed:
                                        (_generatingPaper || _loadingPaper)
                                            ? null
                                            : _openAiGenerateDialog,
                                    icon: const Icon(Icons.auto_awesome_rounded,
                                        size: 16),
                                    label: const Text('AI 生成新卷',
                                        style: TextStyle(fontSize: 13)),
                                  ),
                                ],
                              ),
                            ],
                          ),
                          const SizedBox(height: 14),
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 14, vertical: 12),
                            decoration: CelstShape.squircleDecoration(
                              radius: IosRadius.sm,
                              color: p.accentSoft,
                              side: BorderSide(color: p.accentBorder, width: 0.6),
                            ),
                            child: Row(
                              children: [
                                Icon(Icons.check_circle_rounded,
                                    size: 18, color: p.accent),
                                const SizedBox(width: 10),
                                Expanded(
                                  child: Text(
                                    '当前已选：${_selectedPaper?.title ?? _selectedOnline?.title ?? '正在加载内置真题...'}',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: IosText.subheadline(
                                            color: p.accentDark)
                                        .copyWith(fontWeight: FontWeight.w600),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 12),
                          _buildFilterChips(),
                          const SizedBox(height: 10),
                          if (_loadingPaper)
                            Padding(
                              padding: const EdgeInsets.only(bottom: 10),
                              child: LinearProgressIndicator(color: p.accent),
                            ),
                          Builder(
                            builder: (_) {
                              final entries = _filteredOnlinePapers;
                              if (entries.isEmpty) {
                                return SizedBox(
                                  height: 120,
                                  child: Center(
                                    child: Text(
                                      '正在加载真题题库...',
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: p.textMuted,
                                      ),
                                    ),
                                  ),
                                );
                              }
                              return SizedBox(
                                height: 300,
                                child: Scrollbar(
                                  controller: _desktopListCtrl,
                                  thumbVisibility: true,
                                  child: ListView.separated(
                                    controller: _desktopListCtrl,
                                    itemCount: entries.length,
                                    separatorBuilder: (_, __) => const SizedBox(height: 8),
                                    itemBuilder: (_, i) {
                                      final entry = entries[i];
                                      final isLocal = entry.url.startsWith('local://');
                                      final isReal = _isRealPaper(entry);
                                      final selected = _selectedOnline?.id == entry.id;
                                      return _buildPaperRow(
                                        title: entry.title,
                                        subtitle: entry.topic,
                                        badge: _badgeLabelFor(entry),
                                        isReal: isReal,
                                        selected: selected,
                                        icon: isLocal
                                            ? Icons.auto_awesome_outlined
                                            : (isReal
                                                ? Icons.menu_book_outlined
                                                : Icons.cloud_outlined),
                                        onTap: _loadingPaper
                                            ? null
                                            : () => _selectOnlinePaper(entry),
                                      );
                                    },
                                  ),
                                ),
                              );
                            },
                          ),
                          if (_statusMessage != null) ...[
                            const SizedBox(height: 12),
                            Text(
                              _statusMessage!,
                              style: TextStyle(
                                fontSize: 12.5,
                                color: p.accentDark,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ],
          ),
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
    required IconData icon,
    required VoidCallback? onTap,
  }) {
    final p = CelstColors.of(context);
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(IosRadius.sm),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
        decoration: CelstShape.squircleDecoration(
          radius: IosRadius.sm,
          color: selected ? p.accentSoft : p.fill.withValues(alpha: 0.45),
          side: BorderSide(
            color: selected ? p.accent : Colors.transparent,
            width: selected ? 1.2 : 0.0,
          ),
        ),
        child: Row(
          children: [
            Icon(
              icon,
              size: 18,
              color: selected ? p.accent : p.secondaryLabel,
            ),
            if (badge != null) ...[
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: isReal ? p.accentSoft : p.fill,
                  borderRadius: BorderRadius.circular(IosRadius.capsule),
                ),
                child: Text(
                  badge,
                  style: IosText.caption2(
                    color: isReal ? p.accentDark : p.secondaryLabel,
                  ).copyWith(fontWeight: FontWeight.w700),
                ),
              ),
            ],
            const SizedBox(width: 8),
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
                      color: selected ? p.accentDark : p.label,
                    ).copyWith(
                      fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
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
            if (selected)
              Icon(Icons.check_circle_rounded, size: 18, color: p.accent),
          ],
        ),
      ),
    );
  }

  Widget _buildMobileBody() {
    return SingleChildScrollView(
      padding: celstTabScrollPadding(context),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _buildHomeHeroCard(desktop: false),
              const SizedBox(height: 14),
              _buildStructureList(compact: true),
              const SizedBox(height: 12),
              _buildMobilePaperCard(),
              const SizedBox(height: 14),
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
                    label: const Text(
                      '进入考试',
                      style:
                          TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
                    ),
                  ),
                ),
              ),
            ],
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
          horizontal: compact ? 14 : 18, vertical: compact ? 10 : 12),
      child: Column(
        children: List.generate(items.length, (i) {
          final (code, name, score) = items[i];
          return Column(
            children: [
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 9, vertical: 3),
                      decoration: BoxDecoration(
                        color: p.accentSoft,
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                      ),
                      child: Text(
                        code,
                        style: IosText.caption1(color: p.accentDark)
                            .copyWith(fontWeight: FontWeight.w700),
                      ),
                    ),
                    const SizedBox(width: 12),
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

  Widget _buildMobilePaperCard() {
    final p = CelstColors.of(context);
    final filtered = _filteredOnlinePapers;
    final dropdownItems = <OnlinePaperEntry>[
      ...filtered,
      if (_selectedOnline != null &&
          !filtered.any((e) => e.id == _selectedOnline!.id))
        _selectedOnline!,
    ];
    final activeEntry = dropdownItems.isEmpty
        ? null
        : dropdownItems.firstWhere(
            (e) => e.id == _selectedOnline?.id,
            orElse: () => dropdownItems.first,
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
      padding: const EdgeInsets.all(IosSpacing.s16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '当前试卷',
            style: IosText.footnote(color: p.secondaryLabel)
                .copyWith(fontWeight: FontWeight.w600),
          ),
          const SizedBox(height: 8),
          _buildFilterChips(compact: true),
          const SizedBox(height: 12),
          if (dropdownItems.isNotEmpty && activeEntry != null)
            DropdownButtonFormField<OnlinePaperEntry>(
              key: ValueKey('mobile-paper-$_selectedYear-${activeEntry.id}-${dropdownItems.length}'),
              initialValue: activeEntry,
              isExpanded: true,
              menuMaxHeight: 380,
              dropdownColor: p.dialogBg,
              decoration: InputDecoration(
                labelText: '选择在线试卷',
                isDense: true,
                filled: true,
                fillColor: p.fill.withValues(alpha: 0.55),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(IosRadius.sm),
                  borderSide: BorderSide.none,
                ),
              ),
              items: dropdownItems
                  .map((e) => DropdownMenuItem(
                        value: e,
                        child: Text(
                          e.topic != null && e.topic!.isNotEmpty
                              ? '${e.title} · ${e.topic}'
                              : e.title,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.footnote(color: p.label),
                        ),
                      ))
                  .toList(),
              onChanged: _loadingPaper
                  ? null
                  : (v) {
                      if (v != null) _selectOnlinePaper(v);
                    },
            )
          else
            InputDecorator(
              decoration: InputDecoration(
                labelText: '选择在线试卷',
                isDense: true,
                filled: true,
                fillColor: p.fill.withValues(alpha: 0.55),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(IosRadius.sm),
                  borderSide: BorderSide.none,
                ),
              ),
              child: Text(
                '正在加载真题题库...',
                style: IosText.footnote(color: p.secondaryLabel),
              ),
            ),
          const SizedBox(height: 16),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_generatingPaper || _loadingPaper)
                      ? null
                      : _openAiGenerateDialog,
                  icon: const Icon(Icons.auto_awesome_rounded, size: 17),
                  label: const Text('AI 生成新卷',
                      style: TextStyle(fontSize: 13.5)),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_loadingPaper || _generatingPaper)
                      ? null
                      : _importZipPaper,
                  icon: const Icon(Icons.folder_open_rounded, size: 17),
                  label: const Text('导入试卷', style: TextStyle(fontSize: 13.5)),
                ),
              ),
            ],
          ),
          if (_loadingPaper) ...[
            const SizedBox(height: 12),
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
    );
  }
}
