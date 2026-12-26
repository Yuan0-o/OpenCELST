import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../theme/celst_theme.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/live_waveform.dart';

enum SoundCheckPhase { preparing, listening, readyToRecord, recording, recorded }

/// Authentic Guangdong CELST Sound-Check screen (zero subtitles):
/// 1) 1.5s calm pause, then auto-plays sound-check audio
/// 2) Adjusts BOTH 放音音量 (playback) and 录音音量 (recording gain) from 0 to max
/// 3) Record is 10s countdown auto-stop only (or skip) -> Playback / Re-record -> Confirm
class SoundCheckScreen extends StatefulWidget {
  final double initialVolume;
  final double initialRecordVolume;
  final ValueChanged<double>? onVolumeChanged;
  final ValueChanged<double>? onRecordVolumeChanged;
  final void Function(double playbackVolume, double recordVolume) onConfirmed;
  final VoidCallback onBack;

  const SoundCheckScreen({
    super.key,
    this.initialVolume = 1.0,
    this.initialRecordVolume = 0.85,
    this.onVolumeChanged,
    this.onRecordVolumeChanged,
    required this.onConfirmed,
    required this.onBack,
  });

  @override
  State<SoundCheckScreen> createState() => _SoundCheckScreenState();
}

class _SoundCheckScreenState extends State<SoundCheckScreen> {
  static const int kRecordDurationSec = 10;
  static const Duration kInitialPlaybackDelay = Duration(milliseconds: 1500);

  final BoostedAudioPlayer _player = BoostedAudioPlayer();
  final DualTrackRecorder _recorder = DualTrackRecorder();

  StreamSubscription<double>? _levelSub;
  StreamSubscription<void>? _completeSub;
  Timer? _initialDelayTimer;
  Timer? _fallbackTimer;
  Timer? _recordTimer;

  final List<double> _waveLevels = List.filled(36, 0.12, growable: true);

  SoundCheckPhase _phase = SoundCheckPhase.preparing;
  int _audioOpGen = 0;
  double _volume = 1.0;
  double _recordVolume = 0.85;
  double _currentLevel = 0.0;
  int _recordRemainSec = kRecordDurationSec;
  bool _isPlayingBack = false;
  Uint8List? _sampleBytes;
  Uint8List? _recordedWav;
  int _recordedDurationMs = 0;
  String? _errorMsg;

  @override
  void initState() {
    super.initState();
    _volume = widget.initialVolume;
    _recordVolume = widget.initialRecordVolume;
    _recorder.recordVolume = _recordVolume;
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
    _initialDelayTimer = Timer(kInitialPlaybackDelay, () {
      if (!mounted || _phase != SoundCheckPhase.preparing) return;
      _playSample();
    });
  }

  @override
  void dispose() {
    _audioOpGen += 1;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    _completeSub?.cancel();
    _levelSub?.cancel();
    _recorder.dispose();
    _player.dispose();
    super.dispose();
  }

  Future<void> _playSample() async {
    final opGen = ++_audioOpGen;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    if (_phase == SoundCheckPhase.recording) {
      await _recorder.stop();
      _recordTimer?.cancel();
    }
    if (!mounted || opGen != _audioOpGen) return;
    setState(() {
      _phase = SoundCheckPhase.listening;
      _isPlayingBack = false;
      _errorMsg = null;
    });

    try {
      _sampleBytes ??= (await rootBundle.load('assets/audio/soundcheck.mp3'))
          .buffer
          .asUint8List();
      if (!mounted || opGen != _audioOpGen) return;
      await _player.setVolume(_volume);
      if (!mounted || opGen != _audioOpGen) return;
      await _player.playBytes(_sampleBytes!, mimeType: 'audio/mpeg');
      if (!mounted || opGen != _audioOpGen) return;
      _fallbackTimer = Timer(const Duration(seconds: 14), () {
        if (!mounted || opGen != _audioOpGen || _phase != SoundCheckPhase.listening) return;
        setState(() => _phase = SoundCheckPhase.readyToRecord);
      });
    } catch (_) {
      if (!mounted || opGen != _audioOpGen) return;
      setState(() => _phase = SoundCheckPhase.readyToRecord);
    }
  }

  Future<void> _startRecording() async {
    final opGen = ++_audioOpGen;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    await _player.stop();
    if (!mounted || opGen != _audioOpGen) return;
    _recorder.recordVolume = _recordVolume;
    final ok = await _recorder.start();
    if (!mounted || opGen != _audioOpGen) {
      if (ok) await _recorder.stop();
      return;
    }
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
      _recordRemainSec = kRecordDurationSec;
      _currentLevel = 0;
      _phase = SoundCheckPhase.recording;
    });
    _recordTimer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted || _phase != SoundCheckPhase.recording) {
        t.cancel();
        return;
      }
      if (_recordRemainSec <= 1) {
        t.cancel();
        setState(() => _recordRemainSec = 0);
        _stopRecording();
      } else {
        setState(() => _recordRemainSec -= 1);
      }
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
    final opGen = ++_audioOpGen;
    if (_isPlayingBack) {
      await _player.stop();
      if (!mounted || opGen != _audioOpGen) return;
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
      if (!mounted || opGen != _audioOpGen) return;
      setState(() {
        _errorMsg = null;
        _isPlayingBack = true;
      });
      await _player.playBytes(wav, mimeType: 'audio/wav');
    } catch (_) {
      if (!mounted || opGen != _audioOpGen) return;
      setState(() {
        _isPlayingBack = false;
        _errorMsg = '回放失败';
      });
    }
  }

  Future<void> _confirmAndContinue() async {
    _audioOpGen += 1;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    if (_phase == SoundCheckPhase.recording) {
      await _recorder.stop();
    }
    await _player.stop();
    if (!mounted) return;
    widget.onConfirmed(_volume, _recordVolume);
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
            onSkipStep: _confirmAndContinue,
            onVolumeChanged: (v) async {
              setState(() => _volume = v);
              widget.onVolumeChanged?.call(v);
              await _player.setVolume(v);
            },
            onExit: () async {
              _audioOpGen += 1;
              _initialDelayTimer?.cancel();
              _fallbackTimer?.cancel();
              _recordTimer?.cancel();
              if (_phase == SoundCheckPhase.recording) {
                await _recorder.stop();
              }
              await _player.stop();
              if (!mounted) return;
              widget.onBack();
            },
          ),
          Expanded(
            child: SafeArea(
              top: false,
              child: Center(
                child: SingleChildScrollView(
                  padding: EdgeInsets.all(desktop ? 28 : 16),
                  child: ConstrainedBox(
                    constraints: BoxConstraints(maxWidth: desktop ? 1020 : 520),
                    child: desktop ? _buildDesktopLayout() : _buildMobileLayout(),
                  ),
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
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: CelstColors.cardBorder),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(13),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              flex: 5,
              child: Container(
                constraints: const BoxConstraints(minHeight: 360),
                color: const Color(0xFFF8FAFC),
                padding: const EdgeInsets.symmetric(horizontal: 36, vertical: 44),
                child: Center(
                  child: _buildStatusSection(desktop: true),
                ),
              ),
            ),
            Expanded(
              flex: 6,
              child: Container(
                constraints: const BoxConstraints(minHeight: 360),
                decoration: const BoxDecoration(
                  color: Colors.white,
                  border: Border(
                    left: BorderSide(color: Color(0xFFE5ECF4)),
                  ),
                ),
                padding: const EdgeInsets.symmetric(horizontal: 40, vertical: 36),
                child: Center(
                  child: _buildControlSection(desktop: true),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildMobileLayout() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: CelstColors.cardBorder),
          ),
          child: _buildStatusSection(desktop: false),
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

  Widget _buildStatusSection({required bool desktop}) {
    final (statusText, statusColor, statusBg, statusIcon) = switch (_phase) {
      SoundCheckPhase.preparing => (
          '即将播放试音音频...',
          CelstColors.blueDark,
          CelstColors.infoBg,
          Icons.headphones_rounded,
        ),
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
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        Container(
          width: desktop ? 88 : 72,
          height: desktop ? 88 : 72,
          decoration: BoxDecoration(
            color: statusBg,
            shape: BoxShape.circle,
          ),
          child: Icon(statusIcon, size: desktop ? 44 : 36, color: statusColor),
        ),
        SizedBox(height: desktop ? 22 : 16),
        Text(
          statusText,
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: desktop ? 22 : 18.5,
            fontWeight: FontWeight.w700,
            color: statusColor,
          ),
        ),
        if (_phase == SoundCheckPhase.listening || _phase == SoundCheckPhase.preparing) ...[
          const SizedBox(height: 20),
          SizedBox(
            width: desktop ? 220 : 180,
            child: const ClipRRect(
              borderRadius: BorderRadius.all(Radius.circular(999)),
              child: LinearProgressIndicator(
                minHeight: 4,
                color: CelstColors.bluePrimary,
                backgroundColor: Color(0xFFE2E8F0),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildVolumeSliders() {
    Widget sliderRow({
      required IconData icon,
      required String label,
      required double value,
      required Color color,
      required ValueChanged<double> onChanged,
    }) {
      return Row(
        children: [
          Icon(icon, size: 17, color: color),
          const SizedBox(width: 6),
          SizedBox(
            width: 58,
            child: Text(
              label,
              style: const TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: CelstColors.textBody,
              ),
            ),
          ),
          Expanded(
            child: SliderTheme(
              data: SliderTheme.of(context).copyWith(
                trackHeight: 3.5,
                thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 7),
                overlayShape: const RoundSliderOverlayShape(overlayRadius: 14),
                activeTrackColor: color,
                inactiveTrackColor: const Color(0xFFE2E8F0),
                thumbColor: color,
              ),
              child: Slider(value: value, onChanged: onChanged),
            ),
          ),
          SizedBox(
            width: 38,
            child: Text(
              '${(value * 100).round()}%',
              textAlign: TextAlign.right,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: color,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ),
        ],
      );
    }

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFFE5ECF4)),
      ),
      child: Column(
        children: [
          sliderRow(
            icon: Icons.volume_up_rounded,
            label: '放音音量',
            value: _volume,
            color: CelstColors.bluePrimary,
            onChanged: (v) async {
              setState(() => _volume = v);
              widget.onVolumeChanged?.call(v);
              await _player.setVolume(v);
            },
          ),
          const Divider(height: 6, color: Color(0xFFE5ECF4)),
          sliderRow(
            icon: Icons.mic_rounded,
            label: '录音音量',
            value: _recordVolume,
            color: CelstColors.green,
            onChanged: (v) {
              setState(() => _recordVolume = v);
              _recorder.recordVolume = v;
              widget.onRecordVolumeChanged?.call(v);
            },
          ),
        ],
      ),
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
          padding: EdgeInsets.symmetric(horizontal: 12, vertical: desktop ? 12 : 10),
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
                  barCount: desktop ? 28 : 20,
                  height: desktop ? 36 : 30,
                  active: isRecording || _isPlayingBack,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                isRecording
                    ? formatMmSs(_recordRemainSec)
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
        const SizedBox(height: 12),
        _buildVolumeSliders(),
        if (_errorMsg != null) ...[
          const SizedBox(height: 10),
          Text(
            _errorMsg!,
            textAlign: TextAlign.center,
            style: const TextStyle(fontSize: 12.5, color: CelstColors.red, fontWeight: FontWeight.w600),
          ),
        ],
        const SizedBox(height: 18),
        ..._buildPhaseButtons(),
      ],
    );
  }

  List<Widget> _buildPhaseButtons() {
    switch (_phase) {
      case SoundCheckPhase.preparing:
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
          Row(
            children: [
              Expanded(
                child: SizedBox(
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
              ),
              const SizedBox(width: 10),
              Expanded(
                child: SizedBox(
                  height: 44,
                  child: OutlinedButton(
                    onPressed: _confirmAndContinue,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: CelstColors.textBody,
                      side: const BorderSide(color: CelstColors.cardBorder),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                    ),
                    child: const Text('跳过试音', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600)),
                  ),
                ),
              ),
            ],
          ),
        ];

      case SoundCheckPhase.recording:
        return [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            decoration: BoxDecoration(
              color: CelstColors.redBg,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: CelstColors.redBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '录音中，剩余 $_recordRemainSec 秒后自动结束',
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    color: CelstColors.redDark,
                  ),
                ),
                const SizedBox(height: 8),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: ((kRecordDurationSec - _recordRemainSec) / kRecordDurationSec)
                        .clamp(0.0, 1.0),
                    minHeight: 6,
                    backgroundColor: Colors.white,
                    valueColor: const AlwaysStoppedAnimation<Color>(CelstColors.red),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 44,
            child: OutlinedButton(
              onPressed: _confirmAndContinue,
              style: OutlinedButton.styleFrom(
                foregroundColor: CelstColors.textBody,
                side: const BorderSide(color: CelstColors.cardBorder),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              child: const Text('跳过试音', style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600)),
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
