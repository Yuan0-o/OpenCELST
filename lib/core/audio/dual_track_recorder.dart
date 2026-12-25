import 'dart:async';
import 'dart:typed_data';

import 'package:record/record.dart';

import 'pcm_wav_utils.dart';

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

/// Cross-platform in-memory recorder (Web / Windows / Android) capturing 16kHz/16-bit/mono PCM.
class DualTrackRecorder {
  final AudioRecorder _recorder = AudioRecorder();
  StreamSubscription<Uint8List>? _sub;
  final BytesBuilder _buffer = BytesBuilder(copy: false);
  final StreamController<double> _levelCtrl = StreamController<double>.broadcast();
  DateTime? _startedAt;
  bool _isRecording = false;

  bool get isRecording => _isRecording;
  Stream<double> get levelStream => _levelCtrl.stream;

  Future<bool> hasPermission() async {
    try {
      return await _recorder.hasPermission();
    } catch (_) {
      return false;
    }
  }

  Future<bool> start() async {
    if (_isRecording) return true;
    final ok = await hasPermission();
    if (!ok) return false;

    _buffer.clear();
    _startedAt = DateTime.now();
    try {
      final stream = await _recorder.startStream(
        const RecordConfig(
          encoder: AudioEncoder.pcm16bits,
          sampleRate: 16000,
          numChannels: 1,
        ),
      );
      _isRecording = true;
      _sub = stream.listen(
        (chunk) {
          _buffer.add(chunk);
          if (!_levelCtrl.isClosed) {
            _levelCtrl.add(computeRmsLevel(chunk));
          }
        },
        onError: (_) {},
      );
      return true;
    } catch (_) {
      _isRecording = false;
      return false;
    }
  }

  Future<RecordedAudio> stop() async {
    if (!_isRecording) {
      return RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
        durationMs: 0,
      );
    }
    _isRecording = false;
    try {
      await _sub?.cancel();
    } catch (_) {}
    _sub = null;
    try {
      await _recorder.stop();
    } catch (_) {}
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
    try {
      await _recorder.dispose();
    } catch (_) {}
  }
}
