import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/audio/boosted_audio_player.dart';
import '../../core/audio/dual_track_recorder.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/back_navigation_guard.dart';
import '../widgets/exam_chrome.dart';
import '../widgets/live_waveform.dart';

enum SoundCheckPhase { preparing, listening, readyToRecord, recording, recorded }

/// Authentic Guangdong CELST Sound-Check screen (zero subtitles):
/// 1) 1.5s calm pause, then auto-plays sound-check audio
/// 2) "开始录音" stays disabled until the first sample playback completes
/// 3) Adjusts BOTH 放音音量 (playback) and 录音音量 (recording gain) from 0 to max
/// 4) Record is 10s countdown auto-stop only (or skip) -> Playback / Re-record -> Confirm
class SoundCheckScreen extends StatefulWidget {
  final double initialVolume;
  final double initialRecordVolume;
  final ValueChanged<double>? onVolumeChanged;
  final ValueChanged<double>? onRecordVolumeChanged;
  final void Function(double playbackVolume, double recordVolume) onConfirmed;
  final VoidCallback onBack;
  final BoostedAudioPlayer? audioPlayer;
  final Uint8List? initialSampleBytes;

  const SoundCheckScreen({
    super.key,
    this.initialVolume = 1.0,
    this.initialRecordVolume = 0.85,
    this.onVolumeChanged,
    this.onRecordVolumeChanged,
    required this.onConfirmed,
    required this.onBack,
    this.audioPlayer,
    this.initialSampleBytes,
  });

  @override
  State<SoundCheckScreen> createState() => _SoundCheckScreenState();
}

class _SoundCheckScreenState extends State<SoundCheckScreen> {
  static const int kRecordDurationSec = 10;
  static const Duration kInitialPlaybackDelay = Duration(milliseconds: 1500);
  static const double kSamplePlaybackRate = 0.93;

  late final BoostedAudioPlayer _player;
  late final bool _ownsPlayer;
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
  bool _firstSampleCompleted = false;
  bool _isPlayingBack = false;
  Uint8List? _sampleBytes;
  Uint8List? _recordedWav;
  int _recordedDurationMs = 0;
  String? _errorMsg;
  bool _exitDialogOpen = false;
  bool _exiting = false;
  bool _transitioningOut = false;

  @override
  void initState() {
    super.initState();
    _ownsPlayer = widget.audioPlayer == null;
    _player = widget.audioPlayer ?? BoostedAudioPlayer();
    _sampleBytes = widget.initialSampleBytes;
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
        setState(() {
          _firstSampleCompleted = true;
          _phase = SoundCheckPhase.readyToRecord;
        });
      } else if (_isPlayingBack) {
        setState(() => _isPlayingBack = false);
      }
    });
    _initialDelayTimer = Timer(kInitialPlaybackDelay, () {
      if (!mounted || _phase != SoundCheckPhase.preparing) return;
      _playSample();
    });
    // Pre-warm Welcome prompt audio so skipping SoundCheck starts immediately.
    unawaited(rootBundle.load('assets/audio/exam_intro.mp3').then((_) {}, onError: (_) {}));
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
    if (_ownsPlayer) {
      _player.dispose();
    } else {
      _player.stop();
    }
    super.dispose();
  }

  Future<void> _playSample() async {
    unlockAudioOnUserGesture();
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
      await _player.setPlaybackRate(kSamplePlaybackRate);
      if (!mounted || opGen != _audioOpGen) return;
      await _player.playBytes(_sampleBytes!, mimeType: 'audio/mpeg');
      if (!mounted || opGen != _audioOpGen || _phase != SoundCheckPhase.listening) return;
      _fallbackTimer = Timer(const Duration(seconds: 15), () {
        if (!mounted || opGen != _audioOpGen || _phase != SoundCheckPhase.listening) return;
        setState(() {
          _firstSampleCompleted = true;
          _phase = SoundCheckPhase.readyToRecord;
        });
      });
    } catch (_) {
      if (!mounted || opGen != _audioOpGen) return;
      setState(() {
        _firstSampleCompleted = true;
        _phase = SoundCheckPhase.readyToRecord;
      });
    }
  }

  Future<void> _startRecording() async {
    if (!_firstSampleCompleted) return;
    unlockAudioOnUserGesture();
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
    unlockAudioOnUserGesture();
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
      await _player.setPlaybackRate(1.0);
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
    if (_transitioningOut) return;
    unlockAudioOnUserGesture();
    setState(() => _transitioningOut = true);
    _audioOpGen += 1;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    try {
      unawaited(_player.stop().catchError((_) {}));
      if (_phase == SoundCheckPhase.recording) {
        await _recorder.stop().timeout(const Duration(milliseconds: 100)).then((_) {}, onError: (_) {});
      }
    } catch (_) {}
    if (!mounted) return;
    widget.onConfirmed(_volume, _recordVolume);
  }

  Future<void> _stopAllSoundCheckMedia() async {
    _audioOpGen += 1;
    _initialDelayTimer?.cancel();
    _fallbackTimer?.cancel();
    _recordTimer?.cancel();
    if (_phase == SoundCheckPhase.recording) {
      try {
        await _recorder.stop();
      } catch (_) {}
    }
    try {
      await _player.stop();
    } catch (_) {}
  }

  Future<bool> _confirmExitExam() async {
    if (!mounted || _exiting || _exitDialogOpen) return false;
    _exitDialogOpen = true;
    try {
      return await showExamExitConfirmDialog(context);
    } finally {
      _exitDialogOpen = false;
    }
  }

  Future<void> _exitToHome() async {
    final confirmed = await _confirmExitExam();
    if (!confirmed || !mounted || _exiting) return;
    _exiting = true;
    await _stopAllSoundCheckMedia();
    if (!mounted) return;
    widget.onBack();
  }

  Future<bool> _confirmWindowExit() async {
    final confirmed = await _confirmExitExam();
    if (!confirmed || !mounted) return false;
    _exiting = true;
    await _stopAllSoundCheckMedia();
    return true;
  }

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);

    return BackNavigationGuard(
      onBackRequested: _exitToHome,
      enableWebBeforeUnload: true,
      onConfirmAppExit: _confirmWindowExit,
      child: Scaffold(
        body: Column(
          children: [
            CelstTopBar(
              title: '试音',
              activePart: 0,
              showExit: true,
              onSkipStep: _confirmAndContinue,
              onExit: _exitToHome,
            ),
            Expanded(
              child: Stack(
                children: [
                  SafeArea(
                    top: false,
                    child: Center(
                      child: SingleChildScrollView(
                        padding: EdgeInsets.all(desktop ? 28 : 16),
                        child: ConstrainedBox(
                          constraints:
                              BoxConstraints(maxWidth: desktop ? 1020 : 520),
                          child: desktop
                              ? _buildDesktopLayout()
                              : _buildMobileLayout(),
                        ),
                      ),
                    ),
                  ),
                  if (_transitioningOut)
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
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildDesktopLayout() {
    final p = CelstColors.of(context);
    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.7),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          Expanded(
            flex: 5,
            child: Container(
              constraints: const BoxConstraints(minHeight: 360),
              color: p.fill.withValues(alpha: 0.35),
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
              decoration: BoxDecoration(
                border: Border(
                  left: BorderSide(color: p.separator, width: 0.5),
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
    );
  }

  Widget _buildMobileLayout() {
    final p = CelstColors.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        GlassSurface(
          material: GlassMaterial.regular,
          shape: CelstShape.squircle(
            IosRadius.lg,
            side: BorderSide(color: p.borderSubtle, width: 0.7),
          ),
          backdrop: false,
          sheen: false,
          elevated: false,
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
          child: _buildStatusSection(desktop: false),
        ),
        const SizedBox(height: 14),
        GlassSurface(
          material: GlassMaterial.regular,
          shape: CelstShape.squircle(
            IosRadius.lg,
            side: BorderSide(color: p.borderSubtle, width: 0.7),
          ),
          backdrop: false,
          sheen: false,
          elevated: false,
          padding: const EdgeInsets.all(20),
          child: _buildControlSection(desktop: false),
        ),
      ],
    );
  }

  Widget _buildStatusSection({required bool desktop}) {
    final p = CelstColors.of(context);
    final (statusText, statusColor, statusBg, statusIcon) = switch (_phase) {
      SoundCheckPhase.preparing => (
          '即将播放试音音频...',
          p.accentDark,
          p.infoBg,
          Icons.headphones_rounded,
        ),
      SoundCheckPhase.listening => (
          '正在播放试音音频',
          p.accentDark,
          p.infoBg,
          Icons.volume_up_rounded,
        ),
      SoundCheckPhase.readyToRecord => (
          '播放完毕',
          p.textBody,
          p.surfaceMuted,
          Icons.headphones_rounded,
        ),
      SoundCheckPhase.recording => (
          '正在录音',
          p.red,
          p.redBg,
          Icons.mic_rounded,
        ),
      SoundCheckPhase.recorded => (
          _isPlayingBack ? '正在回放录音' : '录音已完成',
          p.greenText,
          p.greenBg,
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
            child: ClipRRect(
              borderRadius: const BorderRadius.all(Radius.circular(999)),
              child: LinearProgressIndicator(
                minHeight: 4,
                color: p.accent,
                backgroundColor: p.progressTrack,
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildVolumeSliders() {
    final p = CelstColors.of(context);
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
          ConstrainedBox(
            constraints: const BoxConstraints(minWidth: 64),
            child: Text(
              label,
              maxLines: 1,
              softWrap: false,
              overflow: TextOverflow.visible,
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: p.textBody,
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
                inactiveTrackColor: p.progressTrack,
                thumbColor: color,
              ),
              child: Slider(value: value, onChanged: onChanged),
            ),
          ),
          ConstrainedBox(
            constraints: const BoxConstraints(minWidth: 46),
            child: Text(
              '${(value * 100).round()}%',
              maxLines: 1,
              softWrap: false,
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
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.md,
        color: p.fill.withValues(alpha: 0.45),
      ),
      child: Column(
        children: [
          sliderRow(
            icon: Icons.volume_up_rounded,
            label: '放音音量',
            value: _volume,
            color: p.accent,
            onChanged: (v) async {
              setState(() => _volume = v);
              widget.onVolumeChanged?.call(v);
              await _player.setVolume(v);
            },
          ),
          Divider(height: 8, thickness: 0.5, color: p.separator),
          sliderRow(
            icon: Icons.mic_rounded,
            label: '录音音量',
            value: _recordVolume,
            color: p.red,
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
    final p = CelstColors.of(context);
    final pct = (_currentLevel * 100).round();
    final isRecording = _phase == SoundCheckPhase.recording;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          padding: EdgeInsets.symmetric(horizontal: 14, vertical: desktop ? 12 : 10),
          decoration: CelstShape.squircleDecoration(
            radius: IosRadius.md,
            color: p.fill.withValues(alpha: 0.45),
            side: BorderSide(
              color: isRecording ? p.redBorder : Colors.transparent,
              width: 0.8,
            ),
          ),
          child: Row(
            children: [
              Icon(
                isRecording ? Icons.mic_rounded : Icons.graphic_eq_rounded,
                size: 18,
                color: isRecording ? p.red : p.secondaryLabel,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: LiveWaveform(
                  levels: _waveLevels,
                  barCount: desktop ? 28 : 20,
                  height: desktop ? 36 : 30,
                  active: isRecording || _isPlayingBack,
                  isRecording: isRecording,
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
                  color: isRecording ? p.red : p.textMuted,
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
            style: TextStyle(fontSize: 12.5, color: p.red, fontWeight: FontWeight.w600),
          ),
        ],
        const SizedBox(height: 18),
        ..._buildPhaseButtons(),
      ],
    );
  }

  List<Widget> _buildPhaseButtons() {
    final p = CelstColors.of(context);
    switch (_phase) {
      case SoundCheckPhase.preparing:
      case SoundCheckPhase.listening:
      case SoundCheckPhase.readyToRecord:
        final canStartRecording = _firstSampleCompleted;
        return [
          SizedBox(
            height: 48,
            child: PressableScale(
              enabled: canStartRecording,
              child: ElevatedButton.icon(
                onPressed: canStartRecording ? _startRecording : null,
                icon: const Icon(Icons.mic_rounded, size: 19),
                label: const Text('开始录音', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
              ),
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            height: 48,
            child: OutlinedButton.icon(
              onPressed: _playSample,
              icon: const Icon(Icons.replay_rounded, size: 19),
              label: const Text('再听一次', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
            ),
          ),
        ];

      case SoundCheckPhase.recording:
        return [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.md,
              color: p.redBg,
              side: BorderSide(color: p.redBorder, width: 0.7),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '录音中，剩余 $_recordRemainSec 秒后自动结束',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                    color: p.redText,
                  ),
                ),
                const SizedBox(height: 8),
                ClipRRect(
                  borderRadius: BorderRadius.circular(IosRadius.capsule),
                  child: LinearProgressIndicator(
                    value: ((kRecordDurationSec - _recordRemainSec) / kRecordDurationSec)
                        .clamp(0.0, 1.0),
                    minHeight: 6,
                    backgroundColor: p.fill,
                    valueColor: AlwaysStoppedAnimation<Color>(p.red),
                  ),
                ),
              ],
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
            child: GlassButton(
              onPressed: _transitioningOut ? null : _confirmAndContinue,
              variant: GlassButtonVariant.filled,
              size: GlassButtonSize.large,
              tintColor: p.green,
              child: _transitioningOut
                  ? const Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        ),
                        SizedBox(width: 8),
                        Text('正在进入考试...', style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.w600)),
                      ],
                    )
                  : const Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.check_rounded, size: 20),
                        SizedBox(width: 6),
                        Text('确认完成录音', style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.w600)),
                      ],
                    ),
            ),
          ),
        ];
    }
  }
}
