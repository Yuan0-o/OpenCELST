import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/audio/boosted_audio_player.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/papers/paper_repository.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';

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

  const HomeScreen({
    super.key,
    required this.keyPool,
    required this.paperRepository,
    this.aiPaperService,
    required this.onEnterSoundCheck,
  });

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  double _volume = 1.0;
  bool _loadingPaper = false;
  bool _generatingPaper = false;
  String? _statusMessage;
  String? _aiStatusText;

  late final CelstPaper _demoPaper = CelstPaper.demoPaper();
  late final OnlinePaperEntry _demoEntry = OnlinePaperEntry(
    id: _demoPaper.id,
    title: _demoPaper.title,
    url: 'builtin://demo',
  );
  late CelstPaper _selectedPaper = _demoPaper;
  final Map<String, CelstPaper> _localPaperCache = {};
  List<OnlinePaperEntry> _onlinePapers = const [];
  OnlinePaperEntry? _selectedOnline;

  @override
  void initState() {
    super.initState();
    _selectedOnline = _demoEntry;
    _loadOnlinePapers();
  }

  Future<void> _loadOnlinePapers() async {
    final items = await widget.paperRepository.fetchOnlineCatalog();
    if (!mounted) return;
    setState(() {
      final localEntries = _onlinePapers
          .where((e) => e.url.startsWith('local://'))
          .toList();
      final localIds = localEntries.map((e) => e.id).toSet();
      _onlinePapers = [
        ...localEntries,
        ...items.where((e) => !localIds.contains(e.id)),
      ];
    });
  }

  void _addAndSelectLocalPaper(CelstPaper paper, {String? status}) {
    final entry = OnlinePaperEntry(
      id: paper.id,
      title: paper.title,
      url: 'local://${paper.id}',
    );
    _localPaperCache[paper.id] = paper;
    setState(() {
      _onlinePapers = [
        entry,
        ..._onlinePapers.where((e) => e.id != entry.id),
      ];
      _selectedPaper = paper;
      _selectedOnline = entry;
      _statusMessage = status;
    });
  }

  Future<void> _importZipPaper() async {
    try {
      final file = await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: ['zip'],
      );
      if (file == null) return;
      final bytes = await file.readAsBytes();
      final paper = PaperRepository.importFromZipBytes(
        bytes,
        fileName: file.name,
      );
      if (!mounted) return;
      _addAndSelectLocalPaper(paper, status: '已导入试卷：${paper.title}');
    } on FormatException catch (e) {
      if (!mounted) return;
      setState(() => _statusMessage = '导入失败：${e.message}');
    } catch (_) {
      if (!mounted) return;
      setState(() => _statusMessage = '导入失败，请确认文件为符合规范的 .zip 试卷包');
    }
  }

  Future<void> _selectOnlinePaper(OnlinePaperEntry entry) async {
    if (entry.id == _demoEntry.id) {
      setState(() {
        _selectedPaper = _demoPaper;
        _selectedOnline = _demoEntry;
        _statusMessage = null;
      });
      return;
    }
    final cached = _localPaperCache[entry.id];
    if (cached != null) {
      setState(() {
        _selectedPaper = cached;
        _selectedOnline = entry;
        _statusMessage = null;
      });
      return;
    }
    setState(() {
      _loadingPaper = true;
      _selectedOnline = entry;
      _statusMessage = '正在加载试卷...';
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
      setState(() => _statusMessage = '加载失败，请稍后重试');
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
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: ExamDifficulty.values
                          .map((d) => ChoiceChip(
                                label: Text(d.label, style: const TextStyle(fontSize: 12.5)),
                                selected: selectedDifficulty == d,
                                selectedColor: CelstColors.infoBg,
                                onSelected: _generatingPaper
                                    ? null
                                    : (sel) {
                                        if (sel) setDlg(() => selectedDifficulty = d);
                                      },
                              ))
                          .toList(),
                    ),
                    const SizedBox(height: 12),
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
                        setDlg(() {});
                        try {
                          final paper = await svc.generatePaper(
                            difficulty: selectedDifficulty,
                            onStatus: (msg) {
                              if (!mounted) return;
                              setState(() => _aiStatusText = msg);
                              setDlg(() {});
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
                          setDlg(() {});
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
    unlockAudioOnUserGesture();
    widget.onEnterSoundCheck(
      ExamStartConfig(
        candidateNo: '202600010088',
        candidateName: '考生',
        practiceMode: false,
        volume: _volume,
        recordVolume: 0.85,
        paper: _selectedPaper,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            title: 'OpenCELST',
            activePart: 0,
            volume: _volume,
            onVolumeChanged: (v) => setState(() => _volume = v),
          ),
          Expanded(
            child: desktop ? _buildDesktopBody() : _buildMobileBody(),
          ),
          desktop ? _buildDesktopBottomBar() : _buildMobileBottomCta(),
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

    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 32),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
          child: IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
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
                        children: [
                          Container(height: 4, color: CelstColors.bluePrimary),
                          Expanded(
                            child: Padding(
                              padding: const EdgeInsets.all(28),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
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
                                              '广东省普通高考英语听说模拟',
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
                                  const SizedBox(height: 24),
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
                                  const Spacer(),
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
                    padding: const EdgeInsets.all(28),
                    decoration: BoxDecoration(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: CelstColors.cardBorder),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Row(
                          children: [
                            const Text(
                              '试卷选择',
                              style: TextStyle(
                                fontSize: 17,
                                fontWeight: FontWeight.w700,
                                color: CelstColors.textPrimary,
                              ),
                            ),
                            const Spacer(),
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
                            const SizedBox(width: 10),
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
                        const SizedBox(height: 16),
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
                                  '当前已选：${_selectedPaper.title}',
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
                        const SizedBox(height: 14),
                        if (_loadingPaper)
                          const Padding(
                            padding: EdgeInsets.only(bottom: 10),
                            child: LinearProgressIndicator(color: CelstColors.bluePrimary),
                          ),
                        _buildPaperRow(
                          title: _demoPaper.title,
                          selected: (_selectedOnline == null || _selectedOnline?.id == _demoEntry.id) &&
                              _selectedPaper.id == _demoPaper.id,
                          icon: Icons.description_outlined,
                          onTap: _loadingPaper
                              ? null
                              : () => setState(() {
                                    _selectedPaper = _demoPaper;
                                    _selectedOnline = _demoEntry;
                                    _statusMessage = null;
                                  }),
                        ),
                        ..._onlinePapers.map(
                          (entry) => Padding(
                            padding: const EdgeInsets.only(top: 8),
                            child: _buildPaperRow(
                              title: entry.title,
                              selected: _selectedOnline?.id == entry.id,
                              icon: entry.url.startsWith('local://')
                                  ? Icons.auto_awesome_outlined
                                  : Icons.cloud_outlined,
                              onTap: _loadingPaper ? null : () => _selectOnlinePaper(entry),
                            ),
                          ),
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
      ),
    );
  }

  Widget _buildPaperRow({
    required String title,
    required bool selected,
    required IconData icon,
    required VoidCallback? onTap,
  }) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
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
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                  color: selected ? CelstColors.blueDark : CelstColors.textPrimary,
                ),
              ),
            ),
            if (selected)
              const Icon(Icons.check_rounded, size: 18, color: CelstColors.bluePrimary),
          ],
        ),
      ),
    );
  }

  Widget _buildDesktopBottomBar() {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.cardBorder, width: 1.5)),
      ),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
          child: Row(
            children: [
              const Icon(Icons.assignment_outlined, size: 18, color: CelstColors.textMuted),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  _selectedPaper.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                    color: CelstColors.textBody,
                  ),
                ),
              ),
              const SizedBox(width: 16),
              SizedBox(
                width: 200,
                height: 46,
                child: ElevatedButton.icon(
                  onPressed: _enterSoundCheck,
                  style: ElevatedButton.styleFrom(
                    backgroundColor: CelstColors.bluePrimary,
                    foregroundColor: Colors.white,
                    elevation: 0,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                  ),
                  icon: const Icon(Icons.mic_none_rounded, size: 20),
                  label: const Text('开始试音', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildMobileBody() {
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(16, 20, 16, 16),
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
          const SizedBox(height: 16),
          _buildStructureList(compact: true),
          const SizedBox(height: 16),
          _buildMobilePaperCard(),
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
    final dropdownItems = <OnlinePaperEntry>[
      _demoEntry,
      ..._onlinePapers.where((e) => e.id != _demoEntry.id),
    ];
    final activeEntry = dropdownItems.firstWhere(
      (e) => e.id == (_selectedOnline?.id ?? _demoEntry.id),
      orElse: () => _demoEntry,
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
          const SizedBox(height: 10),
          DropdownButtonFormField<OnlinePaperEntry>(
            key: ValueKey('mobile-paper-${activeEntry.id}-${dropdownItems.length}'),
            initialValue: activeEntry,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '选择在线试卷',
              isDense: true,
              border: OutlineInputBorder(),
            ),
            items: dropdownItems
                .map((e) => DropdownMenuItem(
                      value: e,
                      child: Text(e.title, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13.5)),
                    ))
                .toList(),
            onChanged: _loadingPaper
                ? null
                : (v) {
                    if (v != null) _selectOnlinePaper(v);
                  },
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

  Widget _buildMobileBottomCta() {
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 14),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.cardBorder, width: 1.5)),
      ),
      child: SizedBox(
        width: double.infinity,
        height: 48,
        child: ElevatedButton.icon(
          onPressed: _enterSoundCheck,
          style: ElevatedButton.styleFrom(
            backgroundColor: CelstColors.bluePrimary,
            foregroundColor: Colors.white,
            elevation: 0,
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
          ),
          icon: const Icon(Icons.mic_none_rounded, size: 20),
          label: const Text('开始试音', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
        ),
      ),
    );
  }
}
