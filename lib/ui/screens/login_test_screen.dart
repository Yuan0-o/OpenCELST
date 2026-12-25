import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../../core/audio/pcm_wav_utils.dart';
import '../../core/auth/xf_key_pool.dart';
import '../../core/models/celst_paper.dart';
import '../../core/papers/paper_repository.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/live_waveform.dart';

class ExamStartConfig {
  final String candidateNo;
  final String candidateName;
  final bool practiceMode;
  final double volume;
  final CelstPaper paper;

  const ExamStartConfig({
    required this.candidateNo,
    required this.candidateName,
    required this.practiceMode,
    required this.volume,
    required this.paper,
  });
}

/// Screen 1: Clean, distraction-free Login & Device Check screen for both mobile and desktop.
class LoginTestScreen extends StatefulWidget {
  final XfKeyPool keyPool;
  final PaperRepository paperRepository;
  final AiPaperService? aiPaperService;
  final ValueChanged<ExamStartConfig> onStartExam;

  const LoginTestScreen({
    super.key,
    required this.keyPool,
    required this.paperRepository,
    this.aiPaperService,
    required this.onStartExam,
  });

  @override
  State<LoginTestScreen> createState() => _LoginTestScreenState();
}

class _LoginTestScreenState extends State<LoginTestScreen> {
  final TextEditingController _noCtrl = TextEditingController(text: '202600010088');
  final AudioPlayer _player = AudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();

  StreamSubscription<double>? _levelSub;
  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);

  double _volume = 1.0;
  double _currentLevel = 0.0;
  bool _practiceMode = true;
  bool _headsetTested = false;
  bool _isRecording = false;
  bool _loadingPaper = false;
  bool _generatingPaper = false;
  String? _aiStatusHint;
  Uint8List? _testWav;
  int _testDurationMs = 0;
  String? _statusMessage;

  late CelstPaper _selectedPaper;
  List<OnlinePaperEntry> _onlinePapers = const [];

  @override
  void initState() {
    super.initState();
    _selectedPaper = CelstPaper.demoPaper();
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted) return;
      setState(() {
        _currentLevel = lvl;
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) {
          _waveLevels.removeAt(0);
        }
      });
    });
    _loadOnlinePapers();
  }

  Future<void> _loadOnlinePapers() async {
    final items = await widget.paperRepository.fetchOnlineCatalog();
    if (!mounted) return;
    setState(() => _onlinePapers = items);
  }

  @override
  void dispose() {
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    _noCtrl.dispose();
    super.dispose();
  }

  Future<void> _playHeadsetTest() async {
    try {
      await _player.setVolume(1.0);
      await _player.stop();
      final wav = generateHeadsetTestWav();
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
      setState(() {
        _headsetTested = true;
        _statusMessage = '已播放测试音，请确认耳机或扬声器清晰有声';
      });
    } catch (e) {
      setState(() => _statusMessage = '播放失败：$e');
    }
  }

  Future<void> _playBeepTest() async {
    try {
      await _player.setVolume(1.0);
      await _player.stop();
      final wav = generateBeepWav();
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
      setState(() => _statusMessage = '已播放开录「滴」声提示音');
    } catch (e) {
      setState(() => _statusMessage = '提示音播放失败：$e');
    }
  }

  Future<void> _toggleMicTest() async {
    if (_isRecording) {
      final recorded = await _recorder.stop();
      if (!mounted) return;
      setState(() {
        _isRecording = false;
        _currentLevel = 0;
        _testWav = recorded.wavBytes;
        _testDurationMs = recorded.durationMs;
        _statusMessage = '已录制 ${(recorded.durationMs / 1000).toStringAsFixed(1)} 秒，可点击「试听」检查清晰度';
      });
    } else {
      await _player.stop();
      final ok = await _recorder.start();
      if (!mounted) return;
      if (!ok) {
        setState(() {
          _statusMessage = '无法开启麦克风：请允许录音权限（网页端需使用 HTTPS 或 localhost）';
        });
        return;
      }
      setState(() {
        _isRecording = true;
        _statusMessage = '正在录音，请朗读试音句并观察下方绿色电平条跳动';
      });
    }
  }

  Future<void> _playMyTestWav() async {
    final wav = _testWav;
    if (wav == null || wav.length <= 44) {
      setState(() => _statusMessage = '请先录制一段试音');
      return;
    }
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
    } catch (e) {
      setState(() => _statusMessage = '回放失败：$e');
    }
  }

  Future<void> _importZipPaper() async {
    try {
      final file = await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: ['zip'],
      );
      if (file == null) return;
      final bytes = await file.readAsBytes();
      final paper = PaperRepository.importFromZipBytes(bytes);
      setState(() {
        _selectedPaper = paper;
        _statusMessage = '已导入：${paper.title}';
      });
    } catch (e) {
      setState(() => _statusMessage = '导入题库失败：$e');
    }
  }

  Future<void> _selectOnlinePaper(OnlinePaperEntry entry) async {
    setState(() {
      _loadingPaper = true;
      _statusMessage = '正在加载：${entry.title}';
    });
    try {
      final paper = await widget.paperRepository.downloadOnlinePaper(entry);
      if (!mounted) return;
      setState(() {
        _selectedPaper = paper;
        _statusMessage = '已加载：${paper.title}';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _statusMessage = '加载失败：$e');
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
  }

  Future<void> _openAiGenerateDialog() async {
    final svc = widget.aiPaperService ?? AiPaperService(widget.keyPool);
    final topicCtrl = TextEditingController();
    var selectedDifficulty = ExamDifficulty.standard;
    final quickTopics = ['随机高考话题', '校园生活', '环境保护', '科技与学习', '传统文化', '志愿服务'];

    await showDialog<void>(
      context: context,
      barrierDismissible: !_generatingPaper,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlg) {
          return AlertDialog(
            title: const Row(
              children: [
                Icon(Icons.auto_awesome, color: CelstColors.bluePrimary, size: 20),
                SizedBox(width: 8),
                Text('AI 一键生成新卷', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
              ],
            ),
            content: SizedBox(
              width: 380,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      '当前可用引擎：${svc.activeEngineSummary}',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: svc.hasAnyEngine ? CelstColors.greenDark : CelstColors.orangeDark,
                      ),
                    ),
                    const SizedBox(height: 10),
                    const Text(
                      '高考模拟难度',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        color: CelstColors.textPrimary,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: ExamDifficulty.values
                          .map((d) => ChoiceChip(
                                label: Text(d.label, style: const TextStyle(fontSize: 12)),
                                selected: selectedDifficulty == d,
                                onSelected: _generatingPaper
                                    ? null
                                    : (sel) {
                                        if (sel) {
                                          setDlg(() => selectedDifficulty = d);
                                        }
                                      },
                              ))
                          .toList(),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      selectedDifficulty.description,
                      style: const TextStyle(fontSize: 11.5, color: CelstColors.textMuted),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: topicCtrl,
                      enabled: !_generatingPaper,
                      decoration: const InputDecoration(
                        labelText: '输入试卷主题（留空则随机）',
                        hintText: '例如：校园阅读节、低碳出行',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                    const SizedBox(height: 10),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: quickTopics
                          .map((t) => ActionChip(
                                label: Text(t, style: const TextStyle(fontSize: 12)),
                                onPressed: _generatingPaper
                                    ? null
                                    : () => topicCtrl.text = t == '随机高考话题' ? '' : t,
                              ))
                          .toList(),
                    ),
                    if (_generatingPaper) ...[
                      const SizedBox(height: 14),
                      const LinearProgressIndicator(color: CelstColors.bluePrimary),
                      const SizedBox(height: 8),
                      Text(
                        _aiStatusHint ?? '正在生成全套模拟卷...',
                        style: const TextStyle(fontSize: 12, color: CelstColors.blueDark),
                      ),
                    ],
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: _generatingPaper ? null : () => _openAiConfigDialog(svc, () => setDlg(() {})),
                child: const Text('AI 配置'),
              ),
              TextButton(
                onPressed: _generatingPaper ? null : () => Navigator.pop(ctx),
                child: const Text('取消'),
              ),
              ElevatedButton.icon(
                onPressed: _generatingPaper
                    ? null
                    : () async {
                        setState(() {
                          _generatingPaper = true;
                          _aiStatusHint = '正在连接大模型...';
                        });
                        setDlg(() {});
                        try {
                          final paper = await svc.generatePaper(
                            topic: topicCtrl.text,
                            difficulty: selectedDifficulty,
                            onStatus: (msg) {
                              if (!mounted) return;
                              setState(() => _aiStatusHint = msg);
                              setDlg(() {});
                            },
                          );
                          if (!mounted) return;
                          setState(() {
                            _selectedPaper = paper;
                            _generatingPaper = false;
                            _statusMessage = '已生成「${selectedDifficulty.label}」新卷：${paper.title}（${paper.audioAssets.isNotEmpty ? "含 ${paper.audioAssets.length} 段真人级配音" : "纯文本卷"}）';
                          });
                          if (ctx.mounted) Navigator.pop(ctx);
                        } catch (e) {
                          if (!mounted) return;
                          setState(() {
                            _generatingPaper = false;
                            _aiStatusHint = '生成失败：$e';
                            _statusMessage = 'AI 出卷失败：$e';
                          });
                          setDlg(() {});
                        }
                      },
                style: ElevatedButton.styleFrom(
                  backgroundColor: CelstColors.bluePrimary,
                  foregroundColor: Colors.white,
                ),
                icon: const Icon(Icons.auto_awesome, size: 16),
                label: Text(_generatingPaper ? '生成中...' : '立即生成'),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _openAiConfigDialog(AiPaperService svc, VoidCallback onSaved) async {
    final baseCtrl = TextEditingController(text: svc.config.apiBaseUrl);
    final tokCtrl = TextEditingController(text: svc.config.apiToken);
    final gemCtrl = TextEditingController(text: svc.config.geminiApiKey);
    final llmBaseCtrl = TextEditingController(text: svc.config.llmBaseUrl);
    final llmKeyCtrl = TextEditingController(text: svc.config.llmApiKey);
    final llmModelCtrl = TextEditingController(text: svc.config.llmModel);

    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('AI 出卷引擎配置', style: TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700)),
        content: SizedBox(
          width: 360,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  '优先级：配音后端 / Gemini / OpenAI兼容大模型 / 星火 Lite。只填你想启用的项即可。',
                  style: TextStyle(fontSize: 12, color: CelstColors.textMuted),
                ),
                const SizedBox(height: 10),
                TextField(
                  controller: baseCtrl,
                  decoration: const InputDecoration(
                    labelText: '配音后端地址',
                    hintText: 'https://api.opencelst.cv',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: tokCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(
                    labelText: '后端访问口令（可选）',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: gemCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(
                    labelText: 'Gemini API Key（可选）',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
                const Divider(height: 18),
                TextField(
                  controller: llmBaseCtrl,
                  decoration: const InputDecoration(
                    labelText: '大模型地址 LLM_BASE_URL',
                    hintText: 'https://api.deepseek.com/v1',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: llmKeyCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(
                    labelText: '大模型 API Key',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: llmModelCtrl,
                  decoration: const InputDecoration(
                    labelText: '模型名 LLM_MODEL',
                    hintText: 'deepseek-chat',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
          ElevatedButton(
            onPressed: () async {
              await svc.saveConfig(AiPaperConfig(
                apiBaseUrl: baseCtrl.text,
                apiToken: tokCtrl.text,
                geminiApiKey: gemCtrl.text,
                llmBaseUrl: llmBaseCtrl.text,
                llmApiKey: llmKeyCtrl.text,
                llmModel: llmModelCtrl.text,
              ));
              onSaved();
              if (mounted) setState(() {});
              if (ctx.mounted) Navigator.pop(ctx);
            },
            style: ElevatedButton.styleFrom(backgroundColor: CelstColors.bluePrimary, foregroundColor: Colors.white),
            child: const Text('保存'),
          ),
        ],
      ),
    );
  }

  Future<void> _openKeyPoolDialog() async {
    final nameCtrl = TextEditingController(text: 'Friend');
    final appIdCtrl = TextEditingController();
    final keyCtrl = TextEditingController();
    final secretCtrl = TextEditingController();

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlgState) {
          final keys = widget.keyPool.allKeys;
          return AlertDialog(
            title: const Text('讯飞密钥池设置', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 17)),
            content: SizedBox(
              width: 360,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      keys.isEmpty
                          ? '当前未配置密钥（本地演示模式）。添加后自动启用真实评测。'
                          : '共 ${keys.length} 组账号（可用 ${widget.keyPool.activeKeyCount} 组），额度耗尽自动切换。',
                      style: const TextStyle(fontSize: 12.5, color: CelstColors.textBody),
                    ),
                    const SizedBox(height: 10),
                    ...keys.map(
                      (k) => Container(
                        margin: const EdgeInsets.only(bottom: 6),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        decoration: BoxDecoration(
                          color: const Color(0xFFF8FAFC),
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(color: CelstColors.cardBorder),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                '${k.name} (${k.appId})',
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                              ),
                            ),
                            if (k.isLocal)
                              IconButton(
                                icon: const Icon(Icons.delete_outline, size: 18, color: CelstColors.red),
                                onPressed: () async {
                                  await widget.keyPool.removeLocalKey(k.appId);
                                  setDlgState(() {});
                                  if (mounted) setState(() {});
                                },
                              ),
                          ],
                        ),
                      ),
                    ),
                    const Divider(height: 18),
                    TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: '备注名', isDense: true, border: OutlineInputBorder())),
                    const SizedBox(height: 8),
                    TextField(controller: appIdCtrl, decoration: const InputDecoration(labelText: 'AppID', isDense: true, border: OutlineInputBorder())),
                    const SizedBox(height: 8),
                    TextField(controller: keyCtrl, decoration: const InputDecoration(labelText: 'APIKey', isDense: true, border: OutlineInputBorder())),
                    const SizedBox(height: 8),
                    TextField(controller: secretCtrl, obscureText: true, decoration: const InputDecoration(labelText: 'APISecret', isDense: true, border: OutlineInputBorder())),
                  ],
                ),
              ),
            ),
            actions: [
              TextButton(
                onPressed: () async {
                  await widget.keyPool.resetCooldowns();
                  setDlgState(() {});
                  if (mounted) setState(() {});
                },
                child: const Text('重置冷却'),
              ),
              TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('关闭')),
              ElevatedButton(
                onPressed: () async {
                  final cred = XfCredential(
                    name: nameCtrl.text.trim(),
                    appId: appIdCtrl.text.trim(),
                    apiKey: keyCtrl.text.trim(),
                    apiSecret: secretCtrl.text.trim(),
                    isLocal: true,
                  );
                  if (!cred.isValid) return;
                  await widget.keyPool.addLocalKey(cred);
                  appIdCtrl.clear();
                  keyCtrl.clear();
                  secretCtrl.clear();
                  setDlgState(() {});
                  if (mounted) setState(() {});
                },
                style: ElevatedButton.styleFrom(backgroundColor: CelstColors.bluePrimary, foregroundColor: Colors.white),
                child: const Text('添加'),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _handleStartExam() async {
    if (_isRecording) {
      await _recorder.stop();
      setState(() => _isRecording = false);
    }
    await _player.stop();
    widget.onStartExam(
      ExamStartConfig(
        candidateNo: _noCtrl.text.trim().isEmpty ? '202600010088' : _noCtrl.text.trim(),
        candidateName: '模拟考生',
        practiceMode: _practiceMode,
        volume: _volume,
        paper: _selectedPaper,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final compact = MediaQuery.of(context).size.width < 760;
    final hasKeys = widget.keyPool.hasKeys;

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            title: compact ? 'OpenCELST 听说模拟' : 'OpenCELST · 广东高考英语听说模拟',
            activePart: 0,
            volume: _volume,
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          Expanded(
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 920),
                child: SingleChildScrollView(
                  padding: EdgeInsets.all(compact ? 12 : 20),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _buildPaperAndModeCard(hasKeys, compact),
                      const SizedBox(height: 12),
                      _buildMicAndAudioCard(compact),
                      if (_statusMessage != null) ...[
                        const SizedBox(height: 10),
                        Text(
                          _statusMessage!,
                          textAlign: TextAlign.center,
                          style: const TextStyle(fontSize: 12.5, color: CelstColors.blueDark, fontWeight: FontWeight.w600),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ),
          ),
          Container(
            padding: EdgeInsets.symmetric(horizontal: compact ? 14 : 24, vertical: 12),
            decoration: const BoxDecoration(
              color: Colors.white,
              border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 1.5)),
            ),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 420),
                child: SizedBox(
                  width: double.infinity,
                  height: 46,
                  child: ElevatedButton.icon(
                    onPressed: _handleStartExam,
                    style: ElevatedButton.styleFrom(
                      backgroundColor: CelstColors.bluePrimary,
                      foregroundColor: Colors.white,
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    icon: const Icon(Icons.play_arrow, size: 22),
                    label: const Text('开始模拟考试', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPaperAndModeCard(bool hasKeys, bool compact) {
    return Container(
      padding: EdgeInsets.all(compact ? 14 : 18),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(Icons.assignment_outlined, color: CelstColors.blueDark, size: 19),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  _selectedPaper.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              ElevatedButton.icon(
                onPressed: _generatingPaper ? null : _openAiGenerateDialog,
                style: ElevatedButton.styleFrom(
                  backgroundColor: CelstColors.bluePrimary,
                  foregroundColor: Colors.white,
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                ),
                icon: const Icon(Icons.auto_awesome, size: 16),
                label: const Text('AI 一键生成新卷', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
              ),
              OutlinedButton.icon(
                onPressed: _loadingPaper ? null : _importZipPaper,
                icon: const Icon(Icons.folder_zip_outlined, size: 16),
                label: const Text('导入模拟卷', style: TextStyle(fontSize: 12.5)),
              ),
              OutlinedButton.icon(
                onPressed: _openKeyPoolDialog,
                icon: Icon(
                  hasKeys ? Icons.key : Icons.tune,
                  size: 16,
                  color: hasKeys ? CelstColors.greenDark : CelstColors.orangeDark,
                ),
                label: Text(
                  hasKeys ? '密钥池 (${widget.keyPool.activeKeyCount})' : '演示模式 · 配 Key',
                  style: TextStyle(
                    fontSize: 12.5,
                    color: hasKeys ? CelstColors.greenDark : CelstColors.orangeDark,
                  ),
                ),
              ),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Text('允许跳过等待', style: TextStyle(fontSize: 12.5, color: CelstColors.textBody)),
                  Switch(
                    value: _practiceMode,
                    activeThumbColor: CelstColors.bluePrimary,
                    onChanged: (v) => setState(() => _practiceMode = v),
                  ),
                ],
              ),
            ],
          ),
          if (_onlinePapers.isNotEmpty) ...[
            const SizedBox(height: 10),
            DropdownButtonFormField<OnlinePaperEntry>(
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: '切换在线题库',
                isDense: true,
                border: OutlineInputBorder(),
              ),
              items: _onlinePapers
                  .map((e) => DropdownMenuItem(
                        value: e,
                        child: Text(e.title, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13)),
                      ))
                  .toList(),
              onChanged: (v) {
                if (v != null) _selectOnlinePaper(v);
              },
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildMicAndAudioCard(bool compact) {
    final pct = (_currentLevel * 100).round();
    return Container(
      padding: EdgeInsets.all(compact ? 14 : 20),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(Icons.headphones, color: CelstColors.blueDark, size: 19),
              const SizedBox(width: 6),
              const Expanded(
                child: Text(
                  '设备试音（建议先测声音和麦克风）',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                ),
              ),
              if (_headsetTested && _testWav != null)
                const Icon(Icons.check_circle, color: CelstColors.green, size: 19),
            ],
          ),
          const Divider(height: 20),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              ElevatedButton.icon(
                onPressed: _playHeadsetTest,
                style: ElevatedButton.styleFrom(
                  backgroundColor: CelstColors.bluePrimary,
                  foregroundColor: Colors.white,
                ),
                icon: const Icon(Icons.volume_up, size: 18),
                label: const Text('测试耳机声音', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
              ),
              OutlinedButton.icon(
                onPressed: _playBeepTest,
                icon: const Icon(Icons.notifications_active_outlined, size: 18),
                label: const Text('试听「滴」声', style: TextStyle(fontSize: 13)),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Container(
            width: double.infinity,
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: const Color(0xFFDCE5F0)),
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(5),
              child: IntrinsicHeight(
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Container(width: 4, color: CelstColors.bluePrimary),
                    const Expanded(
                      child: Padding(
                        padding: EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                        child: Text(
                          '试音句："Welcome to the English listening and speaking test."',
                          style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600, color: CelstColors.textPrimary),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              ElevatedButton.icon(
                onPressed: _toggleMicTest,
                style: ElevatedButton.styleFrom(
                  backgroundColor: _isRecording ? CelstColors.redDark : CelstColors.red,
                  foregroundColor: Colors.white,
                ),
                icon: Icon(_isRecording ? Icons.stop : Icons.mic, size: 18),
                label: Text(_isRecording ? '停止录音' : '开始试音录音', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
              ),
              ElevatedButton.icon(
                onPressed: _testWav == null ? null : _playMyTestWav,
                style: ElevatedButton.styleFrom(
                  backgroundColor: CelstColors.green,
                  foregroundColor: Colors.white,
                ),
                icon: const Icon(Icons.play_arrow, size: 18),
                label: Text(
                  _testWav == null ? '试听录音' : '试听 (${(_testDurationMs / 1000).toStringAsFixed(1)}s)',
                  style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          // Prominent, always-visible live input level meter
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(
                color: _isRecording ? CelstColors.greenBorder : CelstColors.cardBorder,
              ),
            ),
            child: Row(
              children: [
                Text(
                  _isRecording ? '实时电平' : '电平表',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: _isRecording ? CelstColors.greenDark : CelstColors.textMuted,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: LiveWaveform(
                    levels: _waveLevels,
                    barCount: compact ? 20 : 34,
                    height: 30,
                    active: _isRecording || _testWav != null,
                  ),
                ),
                const SizedBox(width: 8),
                SizedBox(
                  width: 38,
                  child: Text(
                    _isRecording ? '$pct%' : '待机',
                    textAlign: TextAlign.right,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      color: _isRecording ? CelstColors.greenDark : CelstColors.textMuted,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
