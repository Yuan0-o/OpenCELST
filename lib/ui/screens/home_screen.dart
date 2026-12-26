import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/app_version.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/papers/paper_repository.dart';
import '../theme/celst_theme.dart';
import '../widgets/difficulty_spectrum_bar.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/floating_glass_nav_bar.dart';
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
  String? _aiStatusText;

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
                  color: selected ? CelstColors.blueDark : CelstColors.textBody,
                ),
              ),
              selected: selected,
              showCheckmark: false,
              visualDensity: VisualDensity.compact,
              selectedColor: CelstColors.infoBg,
              backgroundColor: const Color(0xFFF8FAFC),
              side: BorderSide(
                color: selected ? CelstColors.bluePrimary : const Color(0xFFE5ECF4),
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
      builder: (ctx) => AlertDialog(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
        title: const Row(
          children: [
            Icon(Icons.error_outline_rounded, color: CelstColors.red, size: 22),
            SizedBox(width: 8),
            Text(
              '导入失败',
              style: TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
                color: CelstColors.textPrimary,
              ),
            ),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              reason,
              style: const TextStyle(
                fontSize: 14,
                color: CelstColors.textPrimary,
                height: 1.5,
              ),
            ),
            const SizedBox(height: 10),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: const Color(0xFFF8FAFC),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: const Color(0xFFE5ECF4)),
              ),
              child: const Text(
                '请确认压缩包按 OpenCELST 格式打包：根目录需包含 manifest.json 以及 audio/ 下的完整音频文件。',
                style: TextStyle(
                  fontSize: 12,
                  color: CelstColors.textMuted,
                  height: 1.45,
                ),
              ),
            ),
          ],
        ),
        actions: [
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx),
            style: ElevatedButton.styleFrom(
              backgroundColor: CelstColors.bluePrimary,
              foregroundColor: Colors.white,
              elevation: 0,
            ),
            child: const Text('我知道了'),
          ),
        ],
      ),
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

    await showDialog<void>(
      context: context,
      barrierDismissible: !_generatingPaper,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) {
          return AlertDialog(
            backgroundColor: Colors.white,
            surfaceTintColor: Colors.white,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
            title: const Text(
              'AI 生成模拟卷',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: CelstColors.textPrimary),
            ),
            content: SizedBox(
              width: 360,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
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
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      decoration: BoxDecoration(
                        color: const Color(0xFFF8FAFC),
                        borderRadius: BorderRadius.circular(8),
                        border: Border.all(color: const Color(0xFFE5ECF4)),
                      ),
                      child: Text(
                        selectedDifficulty.description,
                        style: const TextStyle(
                          fontSize: 12,
                          color: CelstColors.textBody,
                          height: 1.4,
                        ),
                      ),
                    ),
                    const SizedBox(height: 10),
                    const Text(
                      '系统将随机抓取视频与主题自动命制试卷',
                      style: TextStyle(fontSize: 12.5, color: CelstColors.textMuted),
                    ),
                    if (_generatingPaper) ...[
                      const SizedBox(height: 16),
                      const LinearProgressIndicator(color: CelstColors.bluePrimary),
                      if (_aiStatusText != null) ...[
                        const SizedBox(height: 8),
                        Text(
                          _aiStatusText!,
                          style: const TextStyle(fontSize: 12, color: CelstColors.textMuted),
                        ),
                      ],
                    ],
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: _generatingPaper ? null : () => Navigator.pop(ctx),
                child: const Text('取消'),
              ),
              ElevatedButton(
                onPressed: _generatingPaper
                    ? null
                    : () async {
                        setState(() {
                          _generatingPaper = true;
                          _aiStatusText = '正在生成...';
                        });
                        if (ctx.mounted) setDlg(() {});
                        try {
                          final paper = await svc.generatePaper(
                            difficulty: selectedDifficulty,
                            onStatus: (msg) {
                              if (!mounted) return;
                              setState(() => _aiStatusText = msg);
                              if (ctx.mounted) setDlg(() {});
                            },
                          );
                          if (!mounted) return;
                          _generatingPaper = false;
                          _addAndSelectLocalPaper(paper);
                          if (ctx.mounted) Navigator.pop(ctx);
                        } catch (_) {
                          if (!mounted) return;
                          setState(() {
                            _generatingPaper = false;
                            _aiStatusText = '生成失败，请稍后重试';
                            _statusMessage = '生成失败，请稍后重试';
                          });
                          if (ctx.mounted) setDlg(() {});
                        }
                      },
                style: ElevatedButton.styleFrom(
                  backgroundColor: CelstColors.bluePrimary,
                  foregroundColor: Colors.white,
                ),
                child: Text(_generatingPaper ? '生成中...' : '立即生成'),
              ),
            ],
          );
        },
      ),
    );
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
                volume: _volume,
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

  Widget _buildDesktopBody() {
    const items = [
      ('Part A', '模仿朗读', '20分'),
      ('Part B', '角色扮演', '16分'),
      ('Part C', '故事复述', '24分'),
    ];

    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        24,
        20,
        24,
        floatingNavBottomClearance(context),
      ),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                flex: 5,
                child: Container(
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: CelstColors.cardBorder),
                  ),
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(11),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Container(height: 4, color: CelstColors.bluePrimary),
                        Padding(
                          padding: const EdgeInsets.all(24),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Row(
                                crossAxisAlignment: CrossAxisAlignment.center,
                                children: [
                                  Image.asset(
                                    'assets/brand/logo.png',
                                    width: 52,
                                    height: 52,
                                    fit: BoxFit.contain,
                                    errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                                  ),
                                  const SizedBox(width: 14),
                                  const Expanded(
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          'OpenCELST',
                                          style: TextStyle(
                                            fontSize: 30,
                                            fontWeight: FontWeight.w800,
                                            color: CelstColors.blueDark,
                                            letterSpacing: -0.5,
                                          ),
                                        ),
                                        SizedBox(height: 4),
                                        Text(
                                          '广东省普通高考英语听说真题',
                                          style: TextStyle(
                                            fontSize: 15.5,
                                            fontWeight: FontWeight.w600,
                                            color: CelstColors.textBody,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                              const SizedBox(height: 16),
                              SizedBox(
                                width: double.infinity,
                                height: 46,
                                child: ElevatedButton.icon(
                                  onPressed: (_selectedPaper == null || _loadingPaper) ? null : _enterSoundCheck,
                                  style: ElevatedButton.styleFrom(
                                    backgroundColor: CelstColors.bluePrimary,
                                    foregroundColor: Colors.white,
                                    elevation: 0,
                                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                                  ),
                                  icon: const Icon(Icons.mic_none_rounded, size: 20),
                                  label: const Text('进入考试', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                                ),
                              ),
                              const SizedBox(height: 20),
                              ...List.generate(items.length, (i) {
                                final (code, name, score) = items[i];
                                return Column(
                                  children: [
                                    Padding(
                                      padding: const EdgeInsets.symmetric(vertical: 11),
                                      child: Row(
                                        children: [
                                          Container(
                                            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                                            decoration: BoxDecoration(
                                              color: CelstColors.infoBg,
                                              borderRadius: BorderRadius.circular(5),
                                            ),
                                            child: Text(
                                              code,
                                              style: const TextStyle(
                                                fontSize: 12.5,
                                                fontWeight: FontWeight.w700,
                                                color: CelstColors.blueDark,
                                              ),
                                            ),
                                          ),
                                          const SizedBox(width: 14),
                                          Expanded(
                                            child: Text(
                                              name,
                                              style: const TextStyle(
                                                fontSize: 15,
                                                fontWeight: FontWeight.w600,
                                                color: CelstColors.textPrimary,
                                              ),
                                            ),
                                          ),
                                          Text(
                                            score,
                                            style: const TextStyle(
                                              fontSize: 14,
                                              fontWeight: FontWeight.w700,
                                              color: CelstColors.textMuted,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                    if (i < items.length - 1)
                                      const Divider(height: 1, color: Color(0xFFEEF2F7)),
                                  ],
                                );
                              }),
                              const SizedBox(height: 20),
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                                decoration: BoxDecoration(
                                  color: const Color(0xFFF8FAFC),
                                  borderRadius: BorderRadius.circular(8),
                                  border: Border.all(color: const Color(0xFFE5ECF4)),
                                ),
                                child: const Row(
                                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                  children: [
                                    Text(
                                      '卷面 60 分',
                                      style: TextStyle(
                                        fontSize: 13,
                                        fontWeight: FontWeight.w600,
                                        color: CelstColors.textBody,
                                      ),
                                    ),
                                    Text(
                                      '折算 20 分',
                                      style: TextStyle(
                                        fontSize: 13,
                                        fontWeight: FontWeight.w700,
                                        color: CelstColors.blueDark,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
                const SizedBox(width: 24),
                Expanded(
                  flex: 7,
                  child: Container(
                    padding: const EdgeInsets.all(24),
                    decoration: BoxDecoration(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: CelstColors.cardBorder),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Wrap(
                          alignment: WrapAlignment.spaceBetween,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            const Text(
                              '试卷选择',
                              style: TextStyle(
                                fontSize: 17,
                                fontWeight: FontWeight.w700,
                                color: CelstColors.textPrimary,
                              ),
                            ),
                            Wrap(
                              spacing: 10,
                              runSpacing: 8,
                              crossAxisAlignment: WrapCrossAlignment.center,
                              children: [
                                OutlinedButton.icon(
                                  onPressed: (_loadingPaper || _generatingPaper) ? null : _importZipPaper,
                                  style: OutlinedButton.styleFrom(
                                    foregroundColor: CelstColors.textBody,
                                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                                    side: const BorderSide(color: CelstColors.cardBorder),
                                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                                  ),
                                  icon: const Icon(Icons.folder_open_outlined, size: 16),
                                  label: const Text('导入本地试卷', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                                ),
                                ElevatedButton.icon(
                                  onPressed: (_generatingPaper || _loadingPaper) ? null : _openAiGenerateDialog,
                                  style: ElevatedButton.styleFrom(
                                    backgroundColor: CelstColors.infoBg,
                                    foregroundColor: CelstColors.blueDark,
                                    elevation: 0,
                                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(8),
                                      side: const BorderSide(color: CelstColors.infoBorder),
                                    ),
                                  ),
                                  icon: const Icon(Icons.auto_awesome, size: 16),
                                  label: const Text('AI 生成新卷', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
                                ),
                              ],
                            ),
                          ],
                        ),
                        const SizedBox(height: 14),
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                          decoration: BoxDecoration(
                            color: CelstColors.infoBg,
                            borderRadius: BorderRadius.circular(8),
                            border: Border.all(color: CelstColors.infoBorder),
                          ),
                          child: Row(
                            children: [
                              const Icon(Icons.check_circle_rounded, size: 18, color: CelstColors.bluePrimary),
                              const SizedBox(width: 10),
                              Expanded(
                                child: Text(
                                  '当前已选：${_selectedPaper?.title ?? _selectedOnline?.title ?? '正在加载内置真题...'}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.w700,
                                    color: CelstColors.blueDark,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 12),
                        _buildFilterChips(),
                        const SizedBox(height: 10),
                        if (_loadingPaper)
                          const Padding(
                            padding: EdgeInsets.only(bottom: 10),
                            child: LinearProgressIndicator(color: CelstColors.bluePrimary),
                          ),
                        Builder(
                          builder: (_) {
                            final entries = _filteredOnlinePapers;
                            if (entries.isEmpty) {
                              return const SizedBox(
                                height: 120,
                                child: Center(
                                  child: Text(
                                    '正在加载真题题库...',
                                    style: TextStyle(
                                      fontSize: 13,
                                      color: CelstColors.textMuted,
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
                            style: const TextStyle(
                              fontSize: 12.5,
                              color: CelstColors.blueDark,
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
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
        decoration: BoxDecoration(
          color: selected ? const Color(0xFFF0F7FF) : const Color(0xFFF8FAFC),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(
            color: selected ? CelstColors.bluePrimary : const Color(0xFFE5ECF4),
            width: selected ? 1.4 : 1.0,
          ),
        ),
        child: Row(
          children: [
            Icon(
              icon,
              size: 18,
              color: selected ? CelstColors.bluePrimary : CelstColors.textMuted,
            ),
            if (badge != null) ...[
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: isReal ? const Color(0xFFEFF6FF) : const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(
                    color: isReal ? const Color(0xFFBFDBFE) : const Color(0xFFE2E8F0),
                  ),
                ),
                child: Text(
                  badge,
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                    color: isReal ? CelstColors.blueDark : CelstColors.textMuted,
                  ),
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
                    style: TextStyle(
                      fontSize: 13.5,
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                      color: selected ? CelstColors.blueDark : CelstColors.textPrimary,
                    ),
                  ),
                  if (subtitle != null && subtitle.trim().isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Text(
                        subtitle.trim(),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: CelstColors.textMuted,
                        ),
                      ),
                    ),
                ],
              ),
            ),
            if (selected)
              const Icon(Icons.check_rounded, size: 18, color: CelstColors.bluePrimary),
          ],
        ),
      ),
    );
  }

  Widget _buildMobileBody() {
    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        16,
        14,
        16,
        floatingNavBottomClearance(context),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Image.asset(
                'assets/brand/logo.png',
                width: 38,
                height: 38,
                fit: BoxFit.contain,
                errorBuilder: (_, __, ___) => const SizedBox.shrink(),
              ),
              const SizedBox(width: 10),
              const Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'OpenCELST',
                      style: TextStyle(
                        fontSize: 18,
                        fontWeight: FontWeight.w800,
                        color: CelstColors.blueDark,
                        letterSpacing: -0.3,
                      ),
                    ),
                    Text(
                      '广东省普通高考英语听说模拟',
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                        color: CelstColors.textBody,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          _buildStructureList(compact: true),
          const SizedBox(height: 12),
          _buildMobilePaperCard(),
          const SizedBox(height: 14),
          SizedBox(
            width: double.infinity,
            height: 48,
            child: ElevatedButton.icon(
              onPressed: (_selectedPaper == null || _loadingPaper) ? null : _enterSoundCheck,
              style: ElevatedButton.styleFrom(
                backgroundColor: CelstColors.bluePrimary,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
              icon: const Icon(Icons.mic_none_rounded, size: 20),
              label: const Text('进入考试', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildStructureList({required bool compact}) {
    const items = [
      ('Part A', '模仿朗读', '20分'),
      ('Part B', '角色扮演', '16分'),
      ('Part C', '故事复述', '24分'),
    ];
    return Container(
      padding: EdgeInsets.symmetric(horizontal: compact ? 14 : 18, vertical: compact ? 10 : 12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.cardBorder),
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
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      decoration: BoxDecoration(
                        color: CelstColors.infoBg,
                        borderRadius: BorderRadius.circular(5),
                      ),
                      child: Text(
                        code,
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: CelstColors.blueDark,
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Text(
                        name,
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w600,
                          color: CelstColors.textPrimary,
                        ),
                      ),
                    ),
                    Text(
                      score,
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                        color: CelstColors.textMuted,
                      ),
                    ),
                  ],
                ),
              ),
              if (i < items.length - 1) const Divider(height: 1, color: Color(0xFFEEF2F7)),
            ],
          );
        }),
      ),
    );
  }

  Widget _buildMobilePaperCard() {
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

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            '当前试卷',
            style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: CelstColors.textMuted),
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
              decoration: const InputDecoration(
                labelText: '选择在线试卷',
                isDense: true,
                border: OutlineInputBorder(),
              ),
              items: dropdownItems
                  .map((e) => DropdownMenuItem(
                        value: e,
                        child: Text(
                          e.topic != null && e.topic!.isNotEmpty
                              ? '${e.title} · ${e.topic}'
                              : e.title,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 13.5),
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
            const InputDecorator(
              decoration: InputDecoration(
                labelText: '选择在线试卷',
                isDense: true,
                border: OutlineInputBorder(),
              ),
              child: Text(
                '正在加载真题题库...',
                style: TextStyle(fontSize: 13.5, color: CelstColors.textMuted),
              ),
            ),
          const SizedBox(height: 18),
          Row(
            children: [
              Expanded(
                child: ElevatedButton.icon(
                  onPressed: (_generatingPaper || _loadingPaper) ? null : _openAiGenerateDialog,
                  style: ElevatedButton.styleFrom(
                    backgroundColor: CelstColors.infoBg,
                    foregroundColor: CelstColors.blueDark,
                    elevation: 0,
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(8),
                      side: const BorderSide(color: CelstColors.infoBorder),
                    ),
                  ),
                  icon: const Icon(Icons.auto_awesome, size: 17),
                  label: const Text('AI 生成新卷', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700)),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: (_loadingPaper || _generatingPaper) ? null : _importZipPaper,
                  style: OutlinedButton.styleFrom(
                    foregroundColor: CelstColors.textBody,
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    side: const BorderSide(color: CelstColors.cardBorder),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                  ),
                  icon: const Icon(Icons.folder_open_outlined, size: 17),
                  label: const Text('导入试卷', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
                ),
              ),
            ],
          ),
          if (_loadingPaper) ...[
            const SizedBox(height: 12),
            const LinearProgressIndicator(color: CelstColors.bluePrimary),
          ],
          if (_statusMessage != null) ...[
            const SizedBox(height: 10),
            Text(
              _statusMessage!,
              style: const TextStyle(fontSize: 12.5, color: CelstColors.blueDark, fontWeight: FontWeight.w600),
            ),
          ],
        ],
      ),
    );
  }
}
