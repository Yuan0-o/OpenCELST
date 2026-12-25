import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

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

/// Screen 1: Candidate Login & Headset/Microphone Pre-test matching 01_login_test.png
class LoginTestScreen extends StatefulWidget {
  final XfKeyPool keyPool;
  final PaperRepository paperRepository;
  final ValueChanged<ExamStartConfig> onStartExam;

  const LoginTestScreen({
    super.key,
    required this.keyPool,
    required this.paperRepository,
    required this.onStartExam,
  });

  @override
  State<LoginTestScreen> createState() => _LoginTestScreenState();
}

class _LoginTestScreenState extends State<LoginTestScreen> {
  final TextEditingController _noCtrl = TextEditingController(text: '202600010088');
  final TextEditingController _nameCtrl = TextEditingController(text: '模拟考生');
  final AudioPlayer _player = AudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();

  StreamSubscription<double>? _levelSub;
  final List<double> _waveLevels = List.filled(42, 0.14, growable: true);

  double _volume = 0.74;
  bool _practiceMode = true;
  bool _headsetTested = false;
  bool _isPlaying = false;
  bool _isRecording = false;
  bool _loadingPaper = false;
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
        _waveLevels.add(lvl);
        if (_waveLevels.length > 60) {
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
    _nameCtrl.dispose();
    super.dispose();
  }

  Future<void> _playHeadsetTest() async {
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      setState(() => _isPlaying = true);
      final wav = generateHeadsetTestWav();
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
      setState(() {
        _headsetTested = true;
        _statusMessage = '已播放标准测试提示音，请确认耳机清晰有声';
      });
    } catch (e) {
      setState(() {
        _isPlaying = false;
        _statusMessage = '播放提示音失败：$e';
      });
    }
  }

  Future<void> _stopAudio() async {
    await _player.stop();
    if (mounted) setState(() => _isPlaying = false);
  }

  Future<void> _toggleMicTest() async {
    if (_isRecording) {
      final recorded = await _recorder.stop();
      if (!mounted) return;
      setState(() {
        _isRecording = false;
        _testWav = recorded.wavBytes;
        _testDurationMs = recorded.durationMs;
        _statusMessage = '试音已录制 ${(recorded.durationMs / 1000).toStringAsFixed(1)} 秒，可点击“试听我的录音”核对';
      });
    } else {
      await _stopAudio();
      final ok = await _recorder.start();
      if (!mounted) return;
      if (!ok) {
        setState(() {
          _statusMessage = '无法开启麦克风：请确认已授予录音权限（网页端需使用 HTTPS 或 localhost）';
        });
        return;
      }
      setState(() {
        _isRecording = true;
        _statusMessage = '正在试音录音，请朗读试音句后再次点击停止';
      });
    }
  }

  Future<void> _playMyTestWav() async {
    final wav = _testWav;
    if (wav == null || wav.isEmpty) {
      setState(() => _statusMessage = '请先录制一段试音再试听');
      return;
    }
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
      setState(() => _isPlaying = true);
    } catch (e) {
      setState(() => _statusMessage = '回放失败：$e');
    }
  }

  Future<void> _importZipPaper() async {
    try {
      final res = await FilePicker.platform.pickFiles(
        type: FileType.custom,
        allowedExtensions: ['zip'],
        withData: true,
      );
      if (res == null || res.files.isEmpty) return;
      final bytes = res.files.first.bytes;
      if (bytes == null) {
        setState(() => _statusMessage = '未能读取题库文件字节数据');
        return;
      }
      final paper = PaperRepository.importFromZipBytes(bytes);
      setState(() {
        _selectedPaper = paper;
        _statusMessage = '已导入题库包：${paper.title}（包含 ${paper.audioAssets.length} 个音频文件）';
      });
    } catch (e) {
      setState(() => _statusMessage = '导入题库失败：$e');
    }
  }

  Future<void> _selectOnlinePaper(OnlinePaperEntry entry) async {
    setState(() {
      _loadingPaper = true;
      _statusMessage = '正在下载试卷：${entry.title}...';
    });
    try {
      final paper = await widget.paperRepository.downloadOnlinePaper(entry);
      if (!mounted) return;
      setState(() {
        _selectedPaper = paper;
        _statusMessage = '已加载在线试卷：${paper.title}';
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _statusMessage = '下载在线试卷失败：$e');
    } finally {
      if (mounted) setState(() => _loadingPaper = false);
    }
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
            title: const Text('讯飞多账号密钥池管理', style: TextStyle(fontWeight: FontWeight.w700)),
            content: SizedBox(
              width: 480,
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      keys.isEmpty
                          ? '当前未检测到内置或本地密钥，处于【本地演示评分模式】。添加密钥后立即开启讯飞 ISE/IAT/Spark 真实评分。'
                          : '当前共 ${keys.length} 组账号（可用 ${widget.keyPool.activeKeyCount} 组），遇 11200/11201 自动切换下一组。',
                      style: const TextStyle(fontSize: 12.5, color: CelstColors.textBody),
                    ),
                    const SizedBox(height: 10),
                    ...keys.map(
                      (k) => Container(
                        margin: const EdgeInsets.only(bottom: 6),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                        decoration: BoxDecoration(
                          color: const Color(0xFFF8FAFC),
                          borderRadius: BorderRadius.circular(6),
                          border: Border.all(color: CelstColors.cardBorder),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                '${k.name}  (${k.appId})  ${k.isLocal ? "[本机]" : "[内置]"}',
                                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                              ),
                            ),
                            if (widget.keyPool.isCoolingDown(k))
                              const Text('冷却中', style: TextStyle(fontSize: 11, color: CelstColors.orangeDark)),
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
                    const Divider(height: 20),
                    const Text('追加本机讯飞密钥（仅存当前浏览器/设备）：', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
                    const SizedBox(height: 8),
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
                child: const Text('重置冷却状态'),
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
        candidateName: _nameCtrl.text.trim().isEmpty ? '模拟考生' : _nameCtrl.text.trim(),
        practiceMode: _practiceMode,
        volume: _volume,
        paper: _selectedPaper,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.of(context).size.width >= 960;
    final hasKeys = widget.keyPool.hasKeys;
    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            modeLabel: '考前登录与设备检测 · OpenCELST',
            volume: _volume,
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              await _player.setVolume(v);
            },
          ),
          CelstStepBar(
            activeIndex: 0,
            metaText: '当前试卷：${_selectedPaper.title}',
            showSkipBadge: false,
          ),
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(18),
              child: wide
                  ? Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SizedBox(width: 360, child: _buildProfileCard(hasKeys)),
                        const SizedBox(width: 18),
                        Expanded(child: _buildDeviceTestCard()),
                      ],
                    )
                  : Column(
                      children: [
                        _buildProfileCard(hasKeys),
                        const SizedBox(height: 16),
                        _buildDeviceTestCard(),
                      ],
                    ),
            ),
          ),
          _buildBottomCta(),
        ],
      ),
    );
  }

  Widget _buildProfileCard(bool hasKeys) {
    return Container(
      padding: const EdgeInsets.all(22),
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
              Container(
                width: 4,
                height: 18,
                decoration: BoxDecoration(
                  color: CelstColors.bluePrimary,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
              const SizedBox(width: 8),
              const Text(
                '考生身份确认',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Center(
            child: Container(
              width: 118,
              height: 146,
              decoration: BoxDecoration(
                color: const Color(0xFFE5EFFA),
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: const Color(0xFFB9CEE6), width: 2),
              ),
              child: const Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(Icons.person, size: 62, color: Color(0xFF9BB5D4)),
                  SizedBox(height: 4),
                  Text('考生电子照片', style: TextStyle(fontSize: 11.5, color: CelstColors.blueDark, fontWeight: FontWeight.w600)),
                ],
              ),
            ),
          ),
          const SizedBox(height: 10),
          const Text(
            '请核对准考证号与姓名，确认无误后进入试音',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 11.5, color: CelstColors.textMuted),
          ),
          const Divider(height: 24),
          _labeledField('考生考号', _noCtrl),
          const SizedBox(height: 10),
          _labeledField('考生姓名', _nameCtrl),
          const SizedBox(height: 12),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text('机位编号', style: TextStyle(fontSize: 13.5, color: CelstColors.textMuted)),
              const Text('A-01（第 1 考场）', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text('评测引擎', style: TextStyle(fontSize: 13.5, color: CelstColors.textMuted)),
              InkWell(
                onTap: _openKeyPoolDialog,
                borderRadius: BorderRadius.circular(5),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: hasKeys ? const Color(0xFFDCFCE7) : CelstColors.orangeBg,
                    borderRadius: BorderRadius.circular(5),
                    border: Border.all(
                      color: hasKeys ? CelstColors.greenBorder : CelstColors.orangeBorder,
                    ),
                  ),
                  child: Text(
                    hasKeys
                        ? '讯飞密钥池 (${widget.keyPool.activeKeyCount}/${widget.keyPool.keyCount})'
                        : '演示模式 · 点击配 Key',
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      color: hasKeys ? CelstColors.greenDark : CelstColors.orangeDark,
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: CelstColors.cardBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text('当前题库包', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: CelstColors.textBody)),
                const SizedBox(height: 4),
                Text(_selectedPaper.title, style: const TextStyle(fontSize: 12.5, color: CelstColors.blueDark, fontWeight: FontWeight.w600)),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: _loadingPaper ? null : _importZipPaper,
                  icon: const Icon(Icons.folder_zip_outlined, size: 16),
                  label: const Text('导入 .celst.zip 模拟卷', style: TextStyle(fontSize: 12)),
                ),
                if (_onlinePapers.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  DropdownButtonFormField<OnlinePaperEntry>(
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: '或选择在线题库',
                      isDense: true,
                      border: OutlineInputBorder(),
                    ),
                    items: _onlinePapers
                        .map((e) => DropdownMenuItem(
                              value: e,
                              child: Text(e.title, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12)),
                            ))
                        .toList(),
                    onChanged: (v) {
                      if (v != null) _selectOnlinePaper(v);
                    },
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: const Color(0xFFF0F6FF),
              borderRadius: BorderRadius.circular(7),
              border: Border.all(color: const Color(0xFFBFDBFE)),
            ),
            child: Row(
              children: [
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '练习辅助模式（允许跳过等待）',
                        style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: Color(0xFF1E3A8A)),
                      ),
                      Text(
                        '关闭后严格按高考时间自动推进',
                        style: TextStyle(fontSize: 11, color: CelstColors.textMuted),
                      ),
                    ],
                  ),
                ),
                Switch(
                  value: _practiceMode,
                  activeThumbColor: CelstColors.bluePrimary,
                  onChanged: (v) => setState(() => _practiceMode = v),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _labeledField(String label, TextEditingController ctrl) {
    return Row(
      children: [
        SizedBox(
          width: 72,
          child: Text(label, style: const TextStyle(fontSize: 13.5, color: CelstColors.textMuted)),
        ),
        Expanded(
          child: TextField(
            controller: ctrl,
            style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
            decoration: InputDecoration(
              isDense: true,
              contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
              filled: true,
              fillColor: const Color(0xFFF8FAFC),
              border: OutlineInputBorder(borderRadius: BorderRadius.circular(5)),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildDeviceTestCard() {
    final ready = _headsetTested && _testWav != null;
    return Container(
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 12,
            runSpacing: 8,
            children: [
              const Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.headphones, color: CelstColors.blueDark),
                  SizedBox(width: 8),
                  Text(
                    '考前设备检测与试音（请先佩戴好耳麦）',
                    style: TextStyle(fontSize: 17.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark),
                  ),
                ],
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
                decoration: BoxDecoration(
                  color: ready ? const Color(0xFFDCFCE7) : CelstColors.infoBg,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: ready ? CelstColors.greenBorder : CelstColors.infoBorder),
                ),
                child: Text(
                  ready ? '✓ 耳机与麦克风已核验' : '建议先完成耳机与录音试音',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: ready ? CelstColors.greenDark : CelstColors.blueDark,
                  ),
                ),
              ),
            ],
          ),
          const Divider(height: 24),
          // Step 1: Headset
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: const Color(0xFFDCE5F0)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    _numCircle('1'),
                    const SizedBox(width: 8),
                    const Expanded(
                      child: Text(
                        '耳机测试：确认能清晰听到标准原音',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                      ),
                    ),
                    Text(
                      _headsetTested ? '● 已播放验证' : '待测试',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: _headsetTested ? CelstColors.green : CelstColors.textMuted,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 12,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    ElevatedButton.icon(
                      onPressed: _playHeadsetTest,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: CelstColors.bluePrimary,
                        foregroundColor: Colors.white,
                      ),
                      icon: const Icon(Icons.play_arrow),
                      label: const Text('播放原音', style: TextStyle(fontWeight: FontWeight.w700)),
                    ),
                    OutlinedButton.icon(
                      onPressed: _isPlaying ? _stopAudio : null,
                      icon: const Icon(Icons.stop),
                      label: const Text('停止'),
                    ),
                    SizedBox(
                      width: 220,
                      child: Row(
                        children: [
                          const Text('音量', style: TextStyle(fontSize: 12.5, color: CelstColors.textMuted)),
                          Expanded(
                            child: Slider(
                              value: _volume,
                              onChanged: (v) async {
                                setState(() => _volume = v);
                                await _player.setVolume(v);
                              },
                            ),
                          ),
                          Text('${(_volume * 100).round()}%', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: CelstColors.blueDark)),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                const Text(
                  '提示：若听不到声音，请检查浏览器音频权限或系统默认输出设备是否选对耳机。',
                  style: TextStyle(fontSize: 12, color: CelstColors.textMuted),
                ),
              ],
            ),
          ),
          const SizedBox(height: 14),
          // Step 2: Mic
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: const Color(0xFFDCE5F0)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    _numCircle('2'),
                    const SizedBox(width: 8),
                    const Expanded(
                      child: Text(
                        '麦克风测试：请清晰朗读下方英文试音句',
                        style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                      ),
                    ),
                    Text(
                      _isRecording
                          ? '● 正在录音...'
                          : (_testWav != null
                              ? '● 已录制 ${(_testDurationMs / 1000).toStringAsFixed(1)} 秒'
                              : '待测试'),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: _isRecording
                            ? CelstColors.red
                            : (_testWav != null ? CelstColors.green : CelstColors.textMuted),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(6),
                    border: const Border(
                      left: BorderSide(color: CelstColors.bluePrimary, width: 4),
                      top: BorderSide(color: Color(0xFFDCE5F0)),
                      right: BorderSide(color: Color(0xFFDCE5F0)),
                      bottom: BorderSide(color: Color(0xFFDCE5F0)),
                    ),
                  ),
                  child: const Text(
                    '"Welcome to the English listening and speaking test."',
                    style: TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700, color: CelstColors.textPrimary),
                  ),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 12,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    ElevatedButton.icon(
                      onPressed: _toggleMicTest,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _isRecording ? const Color(0xFF991B1B) : CelstColors.red,
                        foregroundColor: Colors.white,
                      ),
                      icon: Icon(_isRecording ? Icons.stop : Icons.mic),
                      label: Text(_isRecording ? '停止试音录音' : '开始试音录音', style: const TextStyle(fontWeight: FontWeight.w700)),
                    ),
                    ElevatedButton.icon(
                      onPressed: _testWav == null ? null : _playMyTestWav,
                      style: ElevatedButton.styleFrom(
                        backgroundColor: CelstColors.green,
                        foregroundColor: Colors.white,
                      ),
                      icon: const Icon(Icons.volume_up),
                      label: const Text('试听我的录音', style: TextStyle(fontWeight: FontWeight.w700)),
                    ),
                    const Text(
                      '建议麦克风距嘴角 2~3 cm，略低于下唇避免喷麦',
                      style: TextStyle(fontSize: 12, color: CelstColors.textMuted),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(color: const Color(0xFFBBF7D0)),
                  ),
                  child: Row(
                    children: [
                      const Text('实时输入电平：', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: CelstColors.textBody)),
                      Expanded(
                        child: LiveWaveform(
                          levels: _waveLevels,
                          barCount: 42,
                          height: 30,
                          active: _isRecording || _testWav != null,
                        ),
                      ),
                      const SizedBox(width: 10),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: const Color(0xFFDCFCE7),
                          borderRadius: BorderRadius.circular(4),
                        ),
                        child: Text(
                          _isRecording ? '正在拾音' : (_testWav != null ? '录音就绪' : '待机中'),
                          style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, color: CelstColors.greenDark),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          if (_statusMessage != null) ...[
            const SizedBox(height: 10),
            Text(
              _statusMessage!,
              style: const TextStyle(fontSize: 12.5, color: CelstColors.blueDark, fontWeight: FontWeight.w600),
            ),
          ],
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: CelstColors.infoBg,
              borderRadius: BorderRadius.circular(7),
              border: Border.all(color: const Color(0xFFDBEAFE)),
            ),
            child: const Text(
              '考试须知：正式考试包含 Part A 模仿朗读（20分）、Part B 角色扮演（16分）、Part C 故事复述（24分），卷面满分 60 分，最终按 总分 ÷ 3 四舍五入 折算为高考 20 分。听到“嘀”声提示音并看到底部红色“正在录音”后方可开口。',
              style: TextStyle(fontSize: 12.5, color: Color(0xFF1E3A8A), height: 1.55),
            ),
          ),
        ],
      ),
    );
  }

  Widget _numCircle(String n) {
    return Container(
      width: 24,
      height: 24,
      alignment: Alignment.center,
      decoration: const BoxDecoration(color: CelstColors.bluePrimary, shape: BoxShape.circle),
      child: Text(n, style: const TextStyle(color: Colors.white, fontSize: 13, fontWeight: FontWeight.w700)),
    );
  }

  Widget _buildBottomCta() {
    return Container(
      height: 76,
      padding: const EdgeInsets.symmetric(horizontal: 24),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 2)),
      ),
      child: Row(
        children: [
          if (MediaQuery.of(context).size.width >= 900)
            const Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.lock_outline, size: 15, color: CelstColors.greenDark),
                SizedBox(width: 6),
                Text('HTTPS 安全录音通道 · OpenCELST', style: TextStyle(fontSize: 12, color: CelstColors.textBody)),
              ],
            ),
          const Spacer(),
          ElevatedButton(
            onPressed: _handleStartExam,
            style: ElevatedButton.styleFrom(
              backgroundColor: CelstColors.bluePrimary,
              foregroundColor: Colors.white,
              padding: const EdgeInsets.symmetric(horizontal: 38, vertical: 14),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
            ),
            child: const Text('确认设备正常，开始考试  →', style: TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700)),
          ),
          const Spacer(),
          if (MediaQuery.of(context).size.width >= 900)
            const Text('无密钥也可直接体验全流程演示', style: TextStyle(fontSize: 12, color: CelstColors.textMuted)),
        ],
      ),
    );
  }
}
