import 'dart:async';
import 'dart:math';
import 'dart:typed_data';

import 'package:record/record.dart';

import 'pcm_wav_utils.dart';
import 'volume_curve.dart';

class RecordedAudio {
  final Uint8List pcmBytes;
  final Uint8List wavBytes;
  final int durationMs;

  const RecordedAudio({
    required this.pcmBytes,
    required this.wavBytes,
    required this.durationMs,
  });
}

/// Cross-platform in-memory recorder (Web / Windows / MacOS / Linux / Android / iOS) capturing 16kHz/16-bit/mono PCM.
/// Uses both PCM stream RMS and an 80ms getAmplitude() fallback timer so level meters animate
/// reliably even on mobile browsers where stream chunks arrive in large bursts.
class DualTrackRecorder {
  AudioRecorder? _recorder;
  StreamSubscription<Uint8List>? _sub;
  Timer? _ampTimer;
  final BytesBuilder _buffer = BytesBuilder(copy: false);
  final StreamController<double> _levelCtrl = StreamController<double>.broadcast();
  DateTime? _startedAt;
  DateTime? _lastStreamLevelAt;
  bool _isRecording = false;
  bool _isPaused = false;
  bool _pollingAmp = false;
  double _recordVolume = 0.85;

  AudioRecorder _ensureRecorder() => _recorder ??= AudioRecorder();

  bool get isRecording => _isRecording;
  bool get isPaused => _isPaused;
  double get recordVolume => _recordVolume;
  set recordVolume(double v) => _recordVolume = v.clamp(0.0, 1.0);
  double get gain => perceptualRecordGain(_recordVolume);
  Stream<double> get levelStream => _levelCtrl.stream;

  Future<bool> hasPermission({
    Duration timeout = const Duration(seconds: 30),
  }) async {
    try {
      return await _ensureRecorder().hasPermission().timeout(timeout);
    } catch (_) {
      return false;
    }
  }

  Future<bool> start() async {
    if (_isRecording) return true;
    final ok = await hasPermission();
    if (!ok) return false;

    final rec = _ensureRecorder();
    _buffer.clear();
    _startedAt = DateTime.now();
    _lastStreamLevelAt = null;
    for (var attempt = 0; attempt < 2; attempt++) {
      try {
        final stream = await rec.startStream(
          const RecordConfig(
            encoder: AudioEncoder.pcm16bits,
            sampleRate: 16000,
            numChannels: 1,
            autoGain: true,
            echoCancel: true,
            noiseSuppress: true,
          ),
        );
        _isRecording = true;
        _isPaused = false;
        _sub = stream.listen(
          (chunk) {
            if (_isPaused) return;
            final scaled = applyPcmGain(chunk, gain);
            _buffer.add(scaled);
            _lastStreamLevelAt = DateTime.now();
            if (!_levelCtrl.isClosed) {
              _levelCtrl.add(computeRmsLevel(scaled));
            }
          },
          onError: (_) {},
        );
        _startAmplitudeFallback();
        return true;
      } catch (_) {
        _isRecording = false;
        if (attempt == 0) {
          await Future.delayed(const Duration(milliseconds: 180));
        }
      }
    }
    return false;
  }

  void _startAmplitudeFallback() {
    _ampTimer?.cancel();
    _ampTimer = Timer.periodic(const Duration(milliseconds: 80), (_) async {
      if (!_isRecording || _isPaused || _pollingAmp || _levelCtrl.isClosed) return;
      final last = _lastStreamLevelAt;
      if (last != null &&
          DateTime.now().difference(last).inMilliseconds < 120) {
        return;
      }
      final rec = _recorder;
      if (rec == null) return;
      _pollingAmp = true;
      try {
        final amp = await rec
            .getAmplitude()
            .timeout(const Duration(milliseconds: 200));
        if (_isRecording && !_levelCtrl.isClosed) {
          if (gain <= 0.001) {
            _levelCtrl.add(0.0);
          } else {
            _levelCtrl.add(dbToLevel(amp.current + 20.0 * log(gain) / ln10));
          }
        }
      } catch (_) {
        // Ignore platforms where getAmplitude is temporarily unavailable during stream mode.
      } finally {
        _pollingAmp = false;
      }
    });
  }

  Future<void> pause() async {
    if (!_isRecording || _isPaused) return;
    _isPaused = true;
    if (!_levelCtrl.isClosed) {
      _levelCtrl.add(0.0);
    }
    final rec = _recorder;
    if (rec == null) return;
    try {
      await rec.pause().timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }

  Future<void> resume() async {
    if (!_isRecording || !_isPaused) return;
    _isPaused = false;
    final rec = _recorder;
    if (rec == null) return;
    try {
      await rec.resume().timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }

  Future<RecordedAudio> stop() async {
    if (!_isRecording) {
      _isPaused = false;
      return RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
        durationMs: 0,
      );
    }
    _isRecording = false;
    _isPaused = false;
    _ampTimer?.cancel();
    _ampTimer = null;
    final rec = _recorder;
    if (rec != null) {
      try {
        await rec.stop().timeout(const Duration(milliseconds: 200));
      } catch (_) {}
    }
    await Future.delayed(const Duration(milliseconds: 30));
    try {
      await _sub?.cancel();
    } catch (_) {}
    _sub = null;
    if (!_levelCtrl.isClosed) {
      _levelCtrl.add(0);
    }
    final pcm = _buffer.takeBytes();
    final elapsed = _startedAt == null
        ? 0
        : DateTime.now().difference(_startedAt!).inMilliseconds;
    final estimatedMs = pcm.isNotEmpty ? (pcm.length * 1000) ~/ 32000 : elapsed;
    return RecordedAudio(
      pcmBytes: pcm,
      wavBytes: wrapPcm16kMonoAsWav(pcm),
      durationMs: estimatedMs,
    );
  }

  Future<void> dispose() async {
    await stop();
    await _levelCtrl.close();
    final rec = _recorder;
    _recorder = null;
    if (rec == null) return;
    try {
      await rec.dispose().timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }
}
