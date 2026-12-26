import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/audio/dual_track_recorder.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/live_waveform.dart';

enum SoundCheckPhase { listening, readyToRecord, recording, recorded }

/// Authentic Guangdong CELST Sound-Check screen:
/// 1) Auto-plays official sound-check audio ("生活就像海洋... for our health.")
/// 2) User chooses 「再听一次」 or 「开始录音」
/// 3) While recording: live green waveform + 「停止录音」
/// 4) After recording: 「听回放」 / 「重新录音」 / 「确认完成录音」
class SoundCheckScreen extends StatefulWidget {
  final double initialVolume;
  final ValueChanged<double>? onVolumeChanged;
  final ValueChanged<double> onConfirmed;
  final VoidCallback onBack;

  const SoundCheckScreen({
    super.key,
    this.initialVolume = 1.0,
    this.onVolumeChanged,
    required this.onConfirmed,
    required this.onBack,
  });

  @override
  State<SoundCheckScreen> createState() => _SoundCheckScreenState();
}

class _SoundCheckScreenState extends State<SoundCheckScreen> {
  static const String _passageZh = '生活就像海洋，只有意志坚强的人，才能到达彼岸。';
  static const String _passageEn =
      'This is an apple. I like apples. Apples are good for our health.';

  final AudioPlayer _player = AudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();

  StreamSubscription<double>? _levelSub;
  StreamSubscription<void>? _completeSub;
  Timer? _fallbackTimer;
  Timer? _recordTimer;

  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);

  SoundCheckPhase _phase = SoundCheckPhase.listening;
  double _volume = 1.0;
  double _currentLevel = 0.0;
  int _recordSec = 0;
  bool _isPlayingBack = false;
  Uint8List? _sampleBytes;
  Uint8List? _recordedWav;
  int _recordedDurationMs = 0;
  String? _errorMsg;

  @override
  void initState() {
    super.initState();
    _volume = widget.initialVolume;
    _levelSub = _recorder.levelStream.listen((lvl) {
      if (!mounted) return;
      setState(() {
        _currentLevel = lvl;
        _waveLevels.add(lvl);
        if (_waveLevels.length > 48) _waveLevels.removeAt(0);
      });
    });
    _completeSub = _player.onPlayerComplete.listen((_) {
      if (!mounted) return;
      if (_phase == SoundCheckPhase.listening) {
        _fallbackTimer?.cancel();
        setState(() => _phase = SoundCheckPhase.readyToRecord);
      } else if (_isPlayingBack) {
        setState(() => _isPlayingBack = false);
      }
    });
    _playSample();
  }

  @override
  void dispose() {
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    super.dispose();
  }

  Future<void> _playSample() async {
    _fallbackTimer?.cancel();
    if (_phase == SoundCheckPhase.recording) {
      await _recorder.stop();
      _recordTimer?.cancel();
    }
    if (!mounted) return;
    setState(() {
      _phase = SoundCheckPhase.listening;
      _isPlayingBack = false;
      _errorMsg = null;
    });

    try {
      _sampleBytes ??= (await rootBundle.load('assets/audio/soundcheck.mp3'))
          .buffer
          .asUint8List();
      await _player.setVolume(_volume);
      await _player.stop();
      await _player.play(BytesSource(_sampleBytes!, mimeType: 'audio/mpeg'));
      _fallbackTimer = Timer(const Duration(seconds: 14), () {
        if (!mounted || _phase != SoundCheckPhase.listening) return;
        setState(() => _phase = SoundCheckPhase.readyToRecord);
      });
    } catch (_) {
      if (!mounted) return;
      setState(() => _phase = SoundCheckPhase.readyToRecord);
    }
  }

  Future<void> _startRecording() async {
    _fallbackTimer?.cancel();
    await _player.stop();
    final ok = await _recorder.start();
    if (!mounted) return;
    if (!ok) {
      setState(() {
        _errorMsg = '无法开启麦克风，请允许录音权限';
        _phase = SoundCheckPhase.readyToRecord;
      });
      return;
    }
    _recordTimer?.cancel();
    setState(() {
      _errorMsg = null;
      _isPlayingBack = false;
      _recordSec = 0;
      _currentLevel = 0;
      _phase = SoundCheckPhase.recording;
    });
    _recordTimer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted || _phase != SoundCheckPhase.recording) {
        t.cancel();
        return;
      }
      setState(() => _recordSec += 1);
    });
  }

  Future<void> _stopRecording() async {
    _recordTimer?.cancel();
    final recorded = await _recorder.stop();
    if (!mounted) return;
    setState(() {
      _recordedWav = recorded.wavBytes;
      _recordedDurationMs = recorded.durationMs;
      _currentLevel = 0;
      _phase = SoundCheckPhase.recorded;
    });
  }

  Future<void> _togglePlayback() async {
    if (_isPlayingBack) {
      await _player.stop();
      if (!mounted) return;
      setState(() => _isPlayingBack = false);
      return;
    }
    final wav = _recordedWav;
    if (wav == null || wav.length <= 44) {
      setState(() => _errorMsg = '暂无可回放的录音');
      return;
    }
    try {
      await _player.setVolume(_volume);
      await _player.stop();
      setState(() {
        _errorMsg = null;
        _isPlayingBack = true;
      });
      await _player.play(BytesSource(wav, mimeType: 'audio/wav'));
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _isPlayingBack = false;
        _errorMsg = '回放失败';
      });
    }
  }

  Future<void> _confirmAndContinue() async {
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    if (_phase == SoundCheckPhase.recording) {
      await _recorder.stop();
    }
    await _player.stop();
    if (!mounted) return;
    widget.onConfirmed(_volume);
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);

    return Scaffold(
      body: Column(
        children: [
          CelstTopBar(
            title: '试音',
            activePart: 0,
            volume: _volume,
            showExit: true,
            onExit: () async {
              _fallbackTimer?.cancel();
              _recordTimer?.cancel();
              if (_phase == SoundCheckPhase.recording) {
                await _recorder.stop();
              }
              await _player.stop();
              widget.onBack();
            },
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              widget.onVolumeChanged?.call(v);
              await _player.setVolume(v);
            },
          ),
          Expanded(
            child: Center(
              child: SingleChildScrollView(
                padding: EdgeInsets.all(desktop ? 28 : 16),
                child: ConstrainedBox(
                  constraints: BoxConstraints(maxWidth: desktop ? 960 : 520),
                  child: desktop ? _buildDesktopLayout() : _buildMobileLayout(),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDesktopLayout() {
    return Container(
      padding: const EdgeInsets.all(32),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Expanded(
            flex: 6,
            child: _buildPassageSection(desktop: true),
          ),
          Container(
            width: 1,
            height: 220,
            margin: const EdgeInsets.symmetric(horizontal: 32),
            color: const Color(0xFFE5ECF4),
          ),
          Expanded(
            flex: 5,
            child: _buildControlSection(desktop: true),
          ),
        ],
      ),
    );
  }

  Widget _buildMobileLayout() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: _buildPassageSection(desktop: false),
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: _buildControlSection(desktop: false),
        ),
      ],
    );
  }

  Widget _buildPassageSection({required bool desktop}) {
    final (badgeText, badgeColor, badgeBg, badgeIcon) = switch (_phase) {
      SoundCheckPhase.listening => (
          '正在播放试音音频',
          CelstColors.blueDark,
          CelstColors.infoBg,
          Icons.volume_up_rounded,
        ),
      SoundCheckPhase.readyToRecord => (
          '播放完毕',
          CelstColors.textBody,
          const Color(0xFFF1F5F9),
          Icons.headphones_rounded,
        ),
      SoundCheckPhase.recording => (
          '正在录音',
          CelstColors.red,
          CelstColors.redBg,
          Icons.mic_rounded,
        ),
      SoundCheckPhase.recorded => (
          _isPlayingBack ? '正在回放录音' : '录音已完成',
          CelstColors.greenDark,
          CelstColors.greenBg,
          _isPlayingBack ? Icons.volume_up_rounded : Icons.check_circle_outline_rounded,
        ),
    };

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
          decoration: BoxDecoration(
            color: badgeBg,
            borderRadius: BorderRadius.circular(999),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(badgeIcon, size: 15, color: badgeColor),
              const SizedBox(width: 6),
              Text(
                badgeText,
                style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: badgeColor),
              ),
            ],
          ),
        ),
        SizedBox(height: desktop ? 24 : 18),
        Text(
          _passageZh,
          style: TextStyle(
            fontSize: desktop ? 21 : 18,
            height: 1.55,
            fontWeight: FontWeight.w700,
            color: CelstColors.textPrimary,
          ),
        ),
        const SizedBox(height: 14),
        Text(
          _passageEn,
          style: TextStyle(
            fontSize: desktop ? 19 : 16.5,
            height: 1.55,
            fontWeight: FontWeight.w600,
            color: CelstColors.blueDark,
          ),
        ),
        if (_phase == SoundCheckPhase.listening) ...[
          const SizedBox(height: 22),
          const ClipRRect(
            borderRadius: BorderRadius.all(Radius.circular(999)),
            child: LinearProgressIndicator(
              minHeight: 4,
              color: CelstColors.bluePrimary,
              backgroundColor: Color(0xFFE2E8F0),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildControlSection({required bool desktop}) {
    final pct = (_currentLevel * 100).round();
    final isRecording = _phase == SoundCheckPhase.recording;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(
            color: const Color(0xFFF8FAFC),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(
              color: isRecording ? CelstColors.greenBorder : CelstColors.cardBorder,
            ),
          ),
          child: Row(
            children: [
              Icon(
                isRecording ? Icons.mic_rounded : Icons.graphic_eq_rounded,
                size: 18,
                color: isRecording ? CelstColors.green : CelstColors.textMuted,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: LiveWaveform(
                  levels: _waveLevels,
                  barCount: desktop ? 24 : 20,
                  height: 32,
                  active: isRecording || _isPlayingBack,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                isRecording
                    ? formatMmSs(_recordSec)
                    : (_phase == SoundCheckPhase.recorded
                        ? '${(_recordedDurationMs / 1000).toStringAsFixed(1)}s'
                        : (pct > 0 ? '$pct%' : '')),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: isRecording ? CelstColors.red : CelstColors.textMuted,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ],
          ),
        ),
        if (_errorMsg != null) ...[
          const SizedBox(height: 10),
          Text(
            _errorMsg!,
            textAlign: TextAlign.center,
            style: const TextStyle(fontSize: 12.5, color: CelstColors.red, fontWeight: FontWeight.w600),
          ),
        ],
        const SizedBox(height: 20),
        ..._buildPhaseButtons(),
      ],
    );
  }

  List<Widget> _buildPhaseButtons() {
    switch (_phase) {
      case SoundCheckPhase.listening:
      case SoundCheckPhase.readyToRecord:
        return [
          SizedBox(
            height: 46,
            child: ElevatedButton.icon(
              onPressed: _startRecording,
              style: ElevatedButton.styleFrom(
                backgroundColor: CelstColors.bluePrimary,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              icon: const Icon(Icons.mic_rounded, size: 19),
              label: const Text('开始录音', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 44,
            child: OutlinedButton.icon(
              onPressed: _playSample,
              style: OutlinedButton.styleFrom(
                foregroundColor: CelstColors.blueDark,
                side: const BorderSide(color: CelstColors.infoBorder),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              icon: const Icon(Icons.replay_rounded, size: 18),
              label: const Text('再听一次', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600)),
            ),
          ),
        ];

      case SoundCheckPhase.recording:
        return [
          SizedBox(
            height: 46,
            child: ElevatedButton.icon(
              onPressed: _stopRecording,
              style: ElevatedButton.styleFrom(
                backgroundColor: CelstColors.red,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              icon: const Icon(Icons.stop_rounded, size: 22),
              label: const Text('停止录音', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
            ),
          ),
        ];

      case SoundCheckPhase.recorded:
        return [
          Row(
            children: [
              Expanded(
                child: SizedBox(
                  height: 44,
                  child: OutlinedButton.icon(
                    onPressed: _togglePlayback,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: CelstColors.blueDark,
                      side: const BorderSide(color: CelstColors.infoBorder),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    icon: Icon(_isPlayingBack ? Icons.stop_rounded : Icons.play_arrow_rounded, size: 19),
                    label: Text(
                      _isPlayingBack ? '停止回放' : '听回放',
                      style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: SizedBox(
                  height: 44,
                  child: OutlinedButton.icon(
                    onPressed: _startRecording,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: CelstColors.textBody,
                      side: const BorderSide(color: CelstColors.cardBorder),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    icon: const Icon(Icons.refresh_rounded, size: 18),
                    label: const Text('重新录音', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          SizedBox(
            height: 48,
            child: ElevatedButton.icon(
              onPressed: _confirmAndContinue,
              style: ElevatedButton.styleFrom(
                backgroundColor: CelstColors.green,
                foregroundColor: Colors.white,
                elevation: 0,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              icon: const Icon(Icons.check_rounded, size: 20),
              label: const Text('确认完成录音', style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700)),
            ),
          ),
        ];
    }
  }
}
