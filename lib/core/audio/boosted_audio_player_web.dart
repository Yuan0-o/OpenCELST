import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

import 'volume_curve.dart';

web.AudioContext? _sharedCtx;
bool _gestureUnlockAttached = false;

void _attachGestureUnlockListeners() {
  if (_gestureUnlockAttached) return;
  try {
    final doc = web.document;
    void onGesture(web.Event _) {
      try {
        final ctx = _sharedCtx;
        if (ctx != null && ctx.state == 'suspended') {
          ctx.resume();
        }
      } catch (_) {}
    }

    final listener = onGesture.toJS;
    final opts = web.AddEventListenerOptions(capture: true, passive: true);
    for (final evt in const ['pointerdown', 'touchstart', 'click', 'keydown']) {
      doc.addEventListener(evt, listener, opts);
    }
    _gestureUnlockAttached = true;
  } catch (_) {}
}

web.AudioContext? _ensureContext() {
  try {
    _sharedCtx ??= web.AudioContext();
    _attachGestureUnlockListeners();
    return _sharedCtx;
  } catch (_) {
    return null;
  }
}

/// Must be called synchronously inside a user gesture handler (e.g. button tap)
/// so mobile browsers allow audio playback after a timer delay.
void unlockAudioOnUserGesture() {
  try {
    _attachGestureUnlockListeners();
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
  web.AudioBuffer? _activeBuffer;
  double _segStartOffsetSec = 0.0;
  double _segDurationSec = 0.0;
  double _playedMediaSec = 0.0;
  double _startedCtxTime = 0.0;
  double _playbackRate = 1.0;
  double _volume = 1.0;
  bool _isPaused = false;
  bool _usingWebAudio = false;
  bool _suppressEndEvent = false;
  int? _segmentRemainingMs;
  DateTime? _segmentStartAt;
  int _playGen = 0;
  Duration? _lastDuration;

  BoostedAudioPlayer() {
    _fallbackCompleteSub = _fallbackPlayer.onPlayerComplete.listen((_) {
      _segmentTimer?.cancel();
      _segmentTimer = null;
      _segmentRemainingMs = null;
      _segmentStartAt = null;
      if (!_completeCtrl.isClosed) {
        _completeCtrl.add(null);
      }
    });
  }

  Stream<void> get onPlayerComplete => _completeCtrl.stream;

  double _mappedGain(double vol) => perceptualPlaybackGain(vol);

  void _scheduleFallbackTimer(int gen, int remainingMediaMs) {
    _segmentTimer?.cancel();
    _segmentRemainingMs = remainingMediaMs < 0 ? 0 : remainingMediaMs;
    _segmentStartAt = DateTime.now();
    final wallMs = ((_segmentRemainingMs! / _playbackRate).round()).clamp(10, 600000);
    _segmentTimer = Timer(Duration(milliseconds: wallMs), () {
      if (gen != _playGen || _isPaused) return;
      _segmentRemainingMs = null;
      _segmentStartAt = null;
      _fallbackPlayer.stop();
      if (!_completeCtrl.isClosed) _completeCtrl.add(null);
    });
  }

  void _snapshotFallbackRemaining() {
    final rem = _segmentRemainingMs;
    final start = _segmentStartAt;
    if (rem == null || start == null) return;
    final elapsedMediaMs = (DateTime.now().difference(start).inMilliseconds * _playbackRate).round();
    _segmentRemainingMs = (rem - elapsedMediaMs).clamp(0, 600000);
    _segmentStartAt = DateTime.now();
  }

  void _startWebAudioBuffer({
    required web.AudioContext ctx,
    required web.AudioBuffer buffer,
    required double startOffsetSec,
    required double durationSec,
    required int gen,
  }) {
    final source = ctx.createBufferSource();
    source.buffer = buffer;
    source.playbackRate.value = _playbackRate;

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

    final myGen = gen;
    source.addEventListener(
      'ended',
      ((web.Event _) {
        if (!_suppressEndEvent && myGen == _playGen && !_isPaused && !_completeCtrl.isClosed) {
          _usingWebAudio = false;
          _activeBuffer = null;
          _disconnectNodes();
          _completeCtrl.add(null);
        }
      }).toJS,
    );

    _source = source;
    _boostNode = boostNode;
    _compressor = compressor;
    _gainNode = gainNode;
    _usingWebAudio = true;
    _suppressEndEvent = false;
    _isPaused = false;
    _startedCtxTime = ctx.currentTime;

    source.start(0, startOffsetSec, durationSec);
  }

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

  Future<void> setPlaybackRate(double rate) async {
    final clamped = rate.clamp(0.5, 2.5);
    if ((clamped - _playbackRate).abs() < 0.001) return;
    if (_usingWebAudio && !_isPaused) {
      final ctx = _sharedCtx;
      if (ctx != null) {
        final elapsed = (ctx.currentTime - _startedCtxTime).clamp(0.0, 3600.0);
        _playedMediaSec = (_playedMediaSec + elapsed * _playbackRate).clamp(0.0, _segDurationSec);
        _startedCtxTime = ctx.currentTime;
      }
      _playbackRate = clamped;
      final src = _source;
      if (src != null) {
        try {
          src.playbackRate.value = _playbackRate;
        } catch (_) {}
      }
      return;
    }
    if (_segmentTimer != null && !_isPaused) {
      _snapshotFallbackRemaining();
    }
    _playbackRate = clamped;
    try {
      await _fallbackPlayer.setPlaybackRate(_playbackRate);
    } catch (_) {}
    if (_segmentRemainingMs != null && !_isPaused) {
      _scheduleFallbackTimer(_playGen, _segmentRemainingMs!);
    }
  }

  Future<void> pause() async {
    if (_isPaused) return;
    if (_usingWebAudio) {
      final ctx = _sharedCtx;
      if (ctx != null) {
        final elapsed = (ctx.currentTime - _startedCtxTime).clamp(0.0, 3600.0);
        _playedMediaSec = (_playedMediaSec + elapsed * _playbackRate).clamp(0.0, _segDurationSec);
      }
      _isPaused = true;
      _suppressEndEvent = true;
      _disconnectNodes();
      return;
    }
    _isPaused = true;
    if (_segmentTimer != null) {
      _snapshotFallbackRemaining();
      _segmentTimer?.cancel();
      _segmentTimer = null;
    }
    try {
      await _fallbackPlayer.pause();
    } catch (_) {}
  }

  Future<void> resume() async {
    if (!_isPaused) return;
    if (_usingWebAudio && _activeBuffer != null) {
      final ctx = _ensureContext();
      if (ctx != null) {
        if (ctx.state == 'suspended') {
          try {
            await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
          } catch (_) {}
        }
        if (ctx.state == 'running') {
          final remaining = (_segDurationSec - _playedMediaSec).clamp(0.0, _segDurationSec);
          if (remaining <= 0.02) {
            _isPaused = false;
            _usingWebAudio = false;
            _activeBuffer = null;
            if (!_completeCtrl.isClosed) _completeCtrl.add(null);
            return;
          }
          _startWebAudioBuffer(
            ctx: ctx,
            buffer: _activeBuffer!,
            startOffsetSec: _segStartOffsetSec + _playedMediaSec,
            durationSec: remaining,
            gen: _playGen,
          );
          return;
        }
      }
    }
    _isPaused = false;
    try {
      await _fallbackPlayer.setPlaybackRate(_playbackRate);
      await _fallbackPlayer.resume();
    } catch (_) {}
    if (_segmentRemainingMs != null && _segmentRemainingMs! > 0) {
      _scheduleFallbackTimer(_playGen, _segmentRemainingMs!);
    }
  }

  Future<Uint8List?> _downloadFirstAvailable(List<String> urls) async {
    for (final raw in urls) {
      final u = raw.trim();
      if (u.isEmpty) continue;
      final uri = Uri.tryParse(u);
      if (uri == null || !uri.hasScheme) continue;
      try {
        final resp = await http.get(uri).timeout(const Duration(seconds: 12));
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
        final buffer = await ctx
            .decodeAudioData(copied.buffer.toJS)
            .toDart
            .timeout(const Duration(seconds: 20));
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
          await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
        } catch (_) {}
      }
      if (ctx.state == 'running') {
        final buffer = await _loadOrDecodeUrls(urls);
        if (gen != _playGen) return _lastDuration;
        if (buffer != null) {
          final totalDur = buffer.duration;
          final clampedStart = safeStart.clamp(0.0, totalDur);
          final clampedEnd = (endSec != null && endSec > clampedStart)
              ? endSec.clamp(clampedStart, totalDur)
              : totalDur;
          final segDur = (clampedEnd - clampedStart).clamp(0.05, totalDur);

          _activeBuffer = buffer;
          _segStartOffsetSec = clampedStart;
          _segDurationSec = segDur;
          _playedMediaSec = 0.0;
          _lastDuration = Duration(milliseconds: (segDur * 1000).round());

          _startWebAudioBuffer(
            ctx: ctx,
            buffer: buffer,
            startOffsetSec: clampedStart,
            durationSec: segDur,
            gen: gen,
          );
          return _lastDuration;
        }
      }
    }

    // Fallback to streaming URL via audioplayers trying ALL URLs with seek + precision timer
    final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    if (validUrls.isEmpty) return null;
    for (final candidate in validUrls) {
      try {
        _isPaused = false;
        _usingWebAudio = false;
        final targetVol = _mappedGain(_volume);
        await _fallbackPlayer.setVolume(safeStart > 0 ? 0.0 : targetVol);
        await _fallbackPlayer.stop().timeout(const Duration(milliseconds: 350), onTimeout: () {});
        await _fallbackPlayer.play(UrlSource(candidate));
        try {
          await _fallbackPlayer.setPlaybackRate(_playbackRate);
        } catch (_) {}
        if (safeStart > 0) {
          // Give HTML5 <audio> a brief chance to load metadata before seeking
          try {
            await _fallbackPlayer
                .getDuration()
                .timeout(const Duration(milliseconds: 1200));
          } catch (_) {}
          try {
            await _fallbackPlayer
                .seek(Duration(milliseconds: (safeStart * 1000).round()))
                .timeout(const Duration(milliseconds: 1800));
          } catch (_) {}
          try {
            await _fallbackPlayer.setVolume(targetVol);
          } catch (_) {}
        }
        if (endSec != null && endSec > safeStart) {
          final dur = Duration(milliseconds: ((endSec - safeStart) * 1000).round());
          _lastDuration = dur;
          _scheduleFallbackTimer(gen, dur.inMilliseconds);
          return dur;
        }
        _lastDuration = await _fallbackPlayer.getDuration();
        return _lastDuration;
      } catch (_) {
        continue;
      }
    }
    return null;
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    await stop();
    final gen = _playGen;

    // When playback rate != 1.0 (e.g. soundcheck 0.93x / official prompts 1.08x), prefer
    // audioplayers HTML5 <audio> path first so browsers preserve natural pitch.
    if ((_playbackRate - 1.0).abs() > 0.01) {
      try {
        _isPaused = false;
        _usingWebAudio = false;
        await _fallbackPlayer.setVolume(_mappedGain(_volume));
        await _fallbackPlayer.stop();
        await _fallbackPlayer
            .play(BytesSource(bytes, mimeType: mimeType))
            .timeout(const Duration(seconds: 6));
        try {
          await _fallbackPlayer
              .setPlaybackRate(_playbackRate)
              .timeout(const Duration(seconds: 2));
        } catch (_) {}
        _lastDuration = await _fallbackPlayer
            .getDuration()
            .timeout(const Duration(seconds: 3), onTimeout: () => null);
        return _lastDuration;
      } catch (_) {}
    }

    final ctx = _ensureContext();
    if (ctx != null) {
      try {
        if (ctx.state == 'suspended') {
          try {
            await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
          } catch (_) {}
        }
        if (ctx.state == 'running') {
          // Copy bytes before decodeAudioData because browsers detach the transferred ArrayBuffer.
          final copied = Uint8List.fromList(bytes);
          final buffer = await ctx
              .decodeAudioData(copied.buffer.toJS)
              .toDart
              .timeout(const Duration(seconds: 8));
          if (gen != _playGen) return _lastDuration;

          _activeBuffer = buffer;
          _segStartOffsetSec = 0.0;
          _segDurationSec = buffer.duration;
          _playedMediaSec = 0.0;
          _lastDuration = Duration(milliseconds: (buffer.duration * 1000).round());

          _startWebAudioBuffer(
            ctx: ctx,
            buffer: buffer,
            startOffsetSec: 0.0,
            durationSec: buffer.duration,
            gen: gen,
          );
          return _lastDuration;
        }
      } catch (_) {
        _disconnectNodes();
      }
    }

    try {
      _isPaused = false;
      _usingWebAudio = false;
      await _fallbackPlayer.setVolume(_mappedGain(_volume));
      await _fallbackPlayer.stop();
      await _fallbackPlayer.play(BytesSource(bytes, mimeType: mimeType));
      try {
        await _fallbackPlayer.setPlaybackRate(_playbackRate);
      } catch (_) {}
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
    _isPaused = false;
    _usingWebAudio = false;
    _suppressEndEvent = true;
    _activeBuffer = null;
    _playedMediaSec = 0.0;
    _segDurationSec = 0.0;
    _segmentRemainingMs = null;
    _segmentStartAt = null;
    _segmentTimer?.cancel();
    _segmentTimer = null;
    _disconnectNodes();
    try {
      await _fallbackPlayer
          .stop()
          .timeout(const Duration(milliseconds: 350), onTimeout: () {});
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
