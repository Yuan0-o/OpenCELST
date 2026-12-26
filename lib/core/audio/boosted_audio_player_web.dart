import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

import 'volume_curve.dart';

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
/// AudioBufferSourceNode -> boost GainNode (fixed 1.8x) -> DynamicsCompressorNode (safety limiter)
///   -> user fader GainNode (perceptual 36 dB taper) -> destination.
/// Placing the user fader AFTER the limiter guarantees dragging the volume slider never gets
/// compressed or flattened at higher levels.
/// Falls back cleanly to `audioplayers` if Web Audio decoding fails.
/// Supports cached remote URL segments (e.g., real exam Part B / Part C M4A streams).
class BoostedAudioPlayer {
  final AudioPlayer _fallbackPlayer = AudioPlayer();
  final StreamController<void> _completeCtrl = StreamController<void>.broadcast();
  StreamSubscription<void>? _fallbackCompleteSub;

  final Map<String, web.AudioBuffer> _urlBufferCache = {};
  final Map<String, Future<web.AudioBuffer?>> _inFlightDecode = {};
  Timer? _segmentTimer;

  web.AudioBufferSourceNode? _source;
  web.GainNode? _boostNode;
  web.DynamicsCompressorNode? _compressor;
  web.GainNode? _gainNode;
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

  double _mappedGain(double vol) => perceptualPlaybackGain(vol);

  Future<void> setVolume(double v) async {
    _volume = v.clamp(0.0, 1.0);
    final mapped = _mappedGain(_volume);
    final gainNode = _gainNode;
    if (gainNode != null) {
      try {
        final ctx = _sharedCtx;
        if (ctx != null) {
          gainNode.gain.setTargetAtTime(mapped, ctx.currentTime, 0.015);
        } else {
          gainNode.gain.value = mapped;
        }
      } catch (_) {
        try {
          gainNode.gain.value = mapped;
        } catch (_) {}
      }
    }
    try {
      await _fallbackPlayer.setVolume(mapped);
    } catch (_) {}
  }

  Future<Uint8List?> _downloadFirstAvailable(List<String> urls) async {
    for (final raw in urls) {
      final u = raw.trim();
      if (u.isEmpty) continue;
      final uri = Uri.tryParse(u);
      if (uri == null || !uri.hasScheme) continue;
      try {
        final resp = await http.get(uri).timeout(const Duration(seconds: 25));
        if (resp.statusCode == 200 && resp.bodyBytes.length > 1024) {
          return resp.bodyBytes;
        }
      } catch (_) {}
    }
    return null;
  }

  Future<web.AudioBuffer?> _loadOrDecodeUrls(List<String> urls) async {
    final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    if (validUrls.isEmpty) return null;
    final key = validUrls.first;
    final cached = _urlBufferCache[key];
    if (cached != null) return cached;

    final pending = _inFlightDecode[key];
    if (pending != null) return pending;

    final task = () async {
      final ctx = _ensureContext();
      if (ctx == null) return null;
      final bytes = await _downloadFirstAvailable(validUrls);
      if (bytes == null) return null;
      try {
        final copied = Uint8List.fromList(bytes);
        final buffer = await ctx.decodeAudioData(copied.buffer.toJS).toDart;
        _urlBufferCache[key] = buffer;
        return buffer;
      } catch (_) {
        return null;
      }
    }();

    _inFlightDecode[key] = task;
    try {
      return await task;
    } finally {
      _inFlightDecode.remove(key);
    }
  }

  /// Pre-fetches and decodes a remote audio file into memory so segment playback is instant.
  Future<void> prefetchUrls(List<String> urls) async {
    if (urls.isEmpty) return;
    await _loadOrDecodeUrls(urls);
  }

  /// Plays an exact `[startSec, endSec]` segment from the first reachable URL in [urls].
  Future<Duration?> playUrlSegment(
    List<String> urls, {
    double startSec = 0,
    double? endSec,
  }) async {
    await stop();
    final gen = _playGen;
    final safeStart = startSec < 0 ? 0.0 : startSec;

    final ctx = _ensureContext();
    if (ctx != null) {
      if (ctx.state == 'suspended') {
        try {
          await ctx.resume().toDart;
        } catch (_) {}
      }
      final buffer = await _loadOrDecodeUrls(urls);
      if (gen != _playGen) return _lastDuration;
      if (buffer != null) {
        final totalDur = buffer.duration;
        final clampedStart = safeStart.clamp(0.0, totalDur);
        final clampedEnd = (endSec != null && endSec > clampedStart)
            ? endSec.clamp(clampedStart, totalDur)
            : totalDur;
        final segDur = (clampedEnd - clampedStart).clamp(0.05, totalDur);

        final source = ctx.createBufferSource();
        source.buffer = buffer;

        final boostNode = ctx.createGain();
        boostNode.gain.value = 1.8;

        final compressor = ctx.createDynamicsCompressor();
        compressor.threshold.value = -4.0;
        compressor.knee.value = 6.0;
        compressor.ratio.value = 8.0;
        compressor.attack.value = 0.003;
        compressor.release.value = 0.15;

        final gainNode = ctx.createGain();
        gainNode.gain.value = _mappedGain(_volume);

        source.connect(boostNode);
        boostNode.connect(compressor);
        compressor.connect(gainNode);
        gainNode.connect(ctx.destination);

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
        _boostNode = boostNode;
        _compressor = compressor;
        _gainNode = gainNode;
        _lastDuration = Duration(milliseconds: (segDur * 1000).round());

        source.start(0, clampedStart, segDur);
        return _lastDuration;
      }
    }

    // Fallback to streaming URL via audioplayers with seek + precision timer
    final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    if (validUrls.isEmpty) return null;
    try {
      await _fallbackPlayer.setVolume(_mappedGain(_volume));
      await _fallbackPlayer.stop();
      await _fallbackPlayer.play(UrlSource(validUrls.first));
      if (safeStart > 0) {
        await _fallbackPlayer.seek(Duration(milliseconds: (safeStart * 1000).round()));
      }
      if (endSec != null && endSec > safeStart) {
        final dur = Duration(milliseconds: ((endSec - safeStart) * 1000).round());
        _lastDuration = dur;
        _segmentTimer = Timer(dur, () {
          if (gen != _playGen) return;
          _fallbackPlayer.stop();
          if (!_completeCtrl.isClosed) _completeCtrl.add(null);
        });
        return dur;
      }
      _lastDuration = await _fallbackPlayer.getDuration();
      return _lastDuration;
    } catch (_) {
      return null;
    }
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

        final boostNode = ctx.createGain();
        boostNode.gain.value = 1.8;

        final compressor = ctx.createDynamicsCompressor();
        compressor.threshold.value = -4.0;
        compressor.knee.value = 6.0;
        compressor.ratio.value = 8.0;
        compressor.attack.value = 0.003;
        compressor.release.value = 0.15;

        final gainNode = ctx.createGain();
        gainNode.gain.value = _mappedGain(_volume);

        source.connect(boostNode);
        boostNode.connect(compressor);
        compressor.connect(gainNode);
        gainNode.connect(ctx.destination);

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
        _boostNode = boostNode;
        _compressor = compressor;
        _gainNode = gainNode;
        _lastDuration = Duration(milliseconds: (buffer.duration * 1000).round());

        source.start(0);
        return _lastDuration;
      } catch (_) {
        _disconnectNodes();
      }
    }

    try {
      await _fallbackPlayer.setVolume(_mappedGain(_volume));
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
    final boost = _boostNode;
    final comp = _compressor;
    final gain = _gainNode;
    _source = null;
    _boostNode = null;
    _compressor = null;
    _gainNode = null;
    if (src != null) {
      try {
        src.stop();
      } catch (_) {}
      try {
        src.disconnect();
      } catch (_) {}
    }
    if (boost != null) {
      try {
        boost.disconnect();
      } catch (_) {}
    }
    if (comp != null) {
      try {
        comp.disconnect();
      } catch (_) {}
    }
    if (gain != null) {
      try {
        gain.disconnect();
      } catch (_) {}
    }
  }

  Future<void> stop() async {
    _playGen += 1;
    _segmentTimer?.cancel();
    _segmentTimer = null;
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
