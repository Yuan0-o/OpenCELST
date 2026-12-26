import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:web/web.dart' as web;

web.AudioContext? _sharedCtx;

web.AudioContext? _ensureContext() {
  try {
    _sharedCtx ??= web.AudioContext();
    return _sharedCtx;
  } catch (_) {
    return null;
  }
}

/// Must be called synchronously inside a user gesture handler (e.g. button tap)
/// so mobile browsers allow audio playback after a timer delay.
void unlockAudioOnUserGesture() {
  try {
    final ctx = _ensureContext();
    if (ctx != null && ctx.state == 'suspended') {
      ctx.resume();
    }
  } catch (_) {}
}

/// No-op on Web (native uses AudioPlayer.global.setAudioContext).
Future<void> configureGlobalAudioContext() async {}

/// Web Audio API boosted playback pipeline:
/// AudioBufferSourceNode -> GainNode (up to 2.2x) -> DynamicsCompressorNode -> destination.
/// Falls back cleanly to `audioplayers` if Web Audio decoding fails.
class BoostedAudioPlayer {
  final AudioPlayer _fallbackPlayer = AudioPlayer();
  final StreamController<void> _completeCtrl = StreamController<void>.broadcast();
  StreamSubscription<void>? _fallbackCompleteSub;

  web.AudioBufferSourceNode? _source;
  web.GainNode? _gainNode;
  web.DynamicsCompressorNode? _compressor;
  double _volume = 1.0;
  int _playGen = 0;
  Duration? _lastDuration;

  BoostedAudioPlayer() {
    _fallbackCompleteSub = _fallbackPlayer.onPlayerComplete.listen((_) {
      if (!_completeCtrl.isClosed) {
        _completeCtrl.add(null);
      }
    });
  }

  Stream<void> get onPlayerComplete => _completeCtrl.stream;

  double _mappedGain(double vol) {
    final v = vol.clamp(0.0, 1.0);
    return v <= 0.001 ? 0.0 : v * 2.2;
  }

  Future<void> setVolume(double v) async {
    _volume = v.clamp(0.0, 1.0);
    try {
      _gainNode?.gain.value = _mappedGain(_volume);
    } catch (_) {}
    try {
      await _fallbackPlayer.setVolume(_volume);
    } catch (_) {}
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    await stop();
    final gen = _playGen;

    final ctx = _ensureContext();
    if (ctx != null) {
      try {
        if (ctx.state == 'suspended') {
          try {
            await ctx.resume().toDart;
          } catch (_) {}
        }
        // Copy bytes before decodeAudioData because browsers detach the transferred ArrayBuffer.
        final copied = Uint8List.fromList(bytes);
        final buffer = await ctx.decodeAudioData(copied.buffer.toJS).toDart;
        if (gen != _playGen) return _lastDuration;

        final source = ctx.createBufferSource();
        source.buffer = buffer;

        final gainNode = ctx.createGain();
        gainNode.gain.value = _mappedGain(_volume);

        final compressor = ctx.createDynamicsCompressor();
        compressor.threshold.value = -8.0;
        compressor.knee.value = 8.0;
        compressor.ratio.value = 10.0;
        compressor.attack.value = 0.003;
        compressor.release.value = 0.15;

        source.connect(gainNode);
        gainNode.connect(compressor);
        compressor.connect(ctx.destination);

        source.addEventListener(
          'ended',
          ((web.Event _) {
            if (gen == _playGen && !_completeCtrl.isClosed) {
              _disconnectNodes();
              _completeCtrl.add(null);
            }
          }).toJS,
        );

        _source = source;
        _gainNode = gainNode;
        _compressor = compressor;
        _lastDuration = Duration(milliseconds: (buffer.duration * 1000).round());

        source.start(0);
        return _lastDuration;
      } catch (_) {
        _disconnectNodes();
      }
    }

    try {
      await _fallbackPlayer.setVolume(_volume);
      await _fallbackPlayer.stop();
      await _fallbackPlayer.play(BytesSource(bytes, mimeType: mimeType));
      _lastDuration = await _fallbackPlayer.getDuration();
      return _lastDuration;
    } catch (_) {
      return null;
    }
  }

  Future<Duration?> getDuration() async => _lastDuration;

  void _disconnectNodes() {
    final src = _source;
    final gain = _gainNode;
    final comp = _compressor;
    _source = null;
    _gainNode = null;
    _compressor = null;
    if (src != null) {
      try {
        src.stop();
      } catch (_) {}
      try {
        src.disconnect();
      } catch (_) {}
    }
    if (gain != null) {
      try {
        gain.disconnect();
      } catch (_) {}
    }
    if (comp != null) {
      try {
        comp.disconnect();
      } catch (_) {}
    }
  }

  Future<void> stop() async {
    _playGen += 1;
    _disconnectNodes();
    try {
      await _fallbackPlayer.stop();
    } catch (_) {}
  }

  Future<void> dispose() async {
    await stop();
    await _fallbackCompleteSub?.cancel();
    await _completeCtrl.close();
    try {
      await _fallbackPlayer.dispose();
    } catch (_) {}
  }
}
