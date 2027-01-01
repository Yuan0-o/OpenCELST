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
        if (ctx != null && ctx.state != 'running') {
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
    if (ctx != null && ctx.state != 'running') {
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
  final StreamController<Duration> _positionCtrl = StreamController<Duration>.broadcast();
  StreamSubscription<void>? _fallbackCompleteSub;
  StreamSubscription<Duration>? _fallbackPositionSub;
  Timer? _positionTicker;

  bool get isPaused => _isPaused;
  Duration? get currentDuration => _lastDuration;
  Stream<Duration> get onPositionChanged => _positionCtrl.stream;

  final Map<String, web.AudioBuffer> _urlBufferCache = {};
  final Map<String, Future<web.AudioBuffer?>> _inFlightDecode = {};
  Timer? _segmentTimer;
  Timer? _completeDrainTimer;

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
  bool _disposed = false;
  bool _usingWebAudio = false;
  bool _suppressEndEvent = false;
  Future<void> Function()? _deferredStart;
  int? _segmentRemainingMs;
  DateTime? _segmentStartAt;
  int? _segmentEndMs;
  int _segmentExtendedMs = 0;
  int? _lastCheckedPosMs;
  int _stalePosChecks = 0;
  bool _isBeepPlayback = false;
  web.AudioBuffer? _beepBuffer;
  int _beepBufferLen = -1;
  double? _activeVolumeOverride;
  int _playGen = 0;
  Duration? _lastDuration;

  /// Pause/resume single-flight state. Every pause/resume/stop bumps
  /// [_pauseResumeGen]; operations run serialized on [_pauseResumeChain]
  /// and a superseded operation drops out instead of landing late.
  /// Without this, two concurrent resume() calls both passed the
  /// `_isPaused` check while awaiting `AudioContext.resume()` and each
  /// started its own AudioBufferSourceNode — two overlapping copies of
  /// the same audio, the first one orphaned and unstoppable.
  int _pauseResumeGen = 0;
  Future<void> _pauseResumeChain = Future<void>.value();
  Future<void>? _resumeInFlight;
  bool _webAudioSourceActive = false;

  BoostedAudioPlayer() {
    _fallbackCompleteSub = _fallbackPlayer.onPlayerComplete.listen((_) {
      if (_disposed || _isPaused) return;
      _segmentTimer?.cancel();
      _segmentTimer = null;
      _completeDrainTimer?.cancel();
      _completeDrainTimer = null;
      _segmentRemainingMs = null;
      _segmentStartAt = null;
      _segmentEndMs = null;
      _segmentExtendedMs = 0;
      _lastCheckedPosMs = null;
      _stalePosChecks = 0;
      if (_isBeepPlayback) {
        if (!_completeCtrl.isClosed) {
          _completeCtrl.add(null);
        }
        return;
      }
      final gen = _playGen;
      _completeDrainTimer = Timer(const Duration(milliseconds: 120), () {
        _completeDrainTimer = null;
        if (_disposed || _isPaused || gen != _playGen) return;
        if (!_completeCtrl.isClosed) {
          _completeCtrl.add(null);
        }
      });
    });
    _fallbackPositionSub = _fallbackPlayer.onPositionChanged.listen((pos) {
      if (_disposed || _usingWebAudio || _positionCtrl.isClosed) return;
      final relMs = (pos.inMilliseconds - (_segStartOffsetSec * 1000).round())
          .clamp(0, 6000000);
      _positionCtrl.add(Duration(milliseconds: relMs));
    });
    _positionTicker = Timer.periodic(const Duration(milliseconds: 120), (_) {
      if (_disposed || _isPaused || !_usingWebAudio || !_webAudioSourceActive || _positionCtrl.isClosed) {
        return;
      }
      final ctx = _sharedCtx;
      if (ctx == null) return;
      final elapsed = (_playedMediaSec + (ctx.currentTime - _startedCtxTime) * _playbackRate)
          .clamp(0.0, _segDurationSec);
      _positionCtrl.add(Duration(milliseconds: (elapsed * 1000).round()));
    });
  }

  Stream<void> get onPlayerComplete => _completeCtrl.stream;

  /// No-op on Web (native uses this to re-assert speakerphone routing after recording).
  void markAudioSessionDirty() {}

  double _mappedGain(double vol) => perceptualPlaybackGain(vol);

  void _scheduleFallbackTimer(
    int gen,
    int remainingMediaMs, {
    int? endMediaMs,
  }) {
    _segmentTimer?.cancel();
    _segmentRemainingMs = remainingMediaMs < 0 ? 0 : remainingMediaMs;
    _segmentStartAt = DateTime.now();
    if (endMediaMs != null) {
      _segmentEndMs = endMediaMs;
    }
    final wallMs = ((_segmentRemainingMs! / _playbackRate).round()).clamp(10, 600000);
    _segmentTimer = Timer(Duration(milliseconds: wallMs), () {
      unawaited(_completeFallbackSegmentIfReached(gen));
    });
  }

  Future<void> _completeFallbackSegmentIfReached(int gen) async {
    if (_disposed || gen != _playGen || _isPaused) return;
    final targetEndMs = _segmentEndMs;
    if (targetEndMs != null && _segmentExtendedMs < 6000) {
      Duration? pos;
      try {
        pos = await _fallbackPlayer
            .getCurrentPosition()
            .timeout(const Duration(milliseconds: 350));
      } catch (_) {}
      if (_disposed || gen != _playGen || _isPaused) return;
      if (pos != null && pos.inMilliseconds < targetEndMs) {
        if (_lastCheckedPosMs != null && pos.inMilliseconds <= _lastCheckedPosMs! + 15) {
          _stalePosChecks += 1;
        } else {
          _stalePosChecks = 0;
        }
        _lastCheckedPosMs = pos.inMilliseconds;
        if (_stalePosChecks < 3) {
          final remainingBudget = 6000 - _segmentExtendedMs;
          if (remainingBudget >= 50) {
            final shortfall =
                (targetEndMs - pos.inMilliseconds).clamp(60, remainingBudget);
            _segmentExtendedMs += shortfall;
            _scheduleFallbackTimer(gen, shortfall, endMediaMs: targetEndMs);
            return;
          }
        }
      } else if (pos == null && _stalePosChecks < 2) {
        _stalePosChecks += 1;
        final remainingBudget = 6000 - _segmentExtendedMs;
        if (remainingBudget >= 100) {
          final step = 250.clamp(100, remainingBudget);
          _segmentExtendedMs += step;
          _scheduleFallbackTimer(gen, step, endMediaMs: targetEndMs);
          return;
        }
      }
    }
    _segmentRemainingMs = null;
    _segmentStartAt = null;
    _segmentEndMs = null;
    _segmentExtendedMs = 0;
    _lastCheckedPosMs = null;
    _stalePosChecks = 0;
    try {
      await _fallbackPlayer
          .stop()
          .timeout(const Duration(milliseconds: 350), onTimeout: () {});
    } catch (_) {}
    if (!_completeCtrl.isClosed) _completeCtrl.add(null);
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
    double? volumeOverride,
  }) {
    // Never let a previous source keep sounding underneath the new one.
    _disconnectNodes();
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
    gainNode.gain.value = _mappedGain(volumeOverride ?? _volume);

    source.connect(boostNode);
    boostNode.connect(compressor);
    compressor.connect(gainNode);
    gainNode.connect(ctx.destination);

    _completeDrainTimer?.cancel();
    _completeDrainTimer = null;

    final myGen = gen;
    final immediateEnd = _isBeepPlayback || volumeOverride != null;
    source.addEventListener(
      'ended',
      ((web.Event _) {
        if (!_suppressEndEvent && myGen == _playGen && !_isPaused && !_completeCtrl.isClosed) {
          if (immediateEnd) {
            _usingWebAudio = false;
            _activeBuffer = null;
            _activeVolumeOverride = null;
            _disconnectNodes();
            _completeCtrl.add(null);
            return;
          }
          _completeDrainTimer?.cancel();
          _completeDrainTimer = Timer(const Duration(milliseconds: 150), () {
            _completeDrainTimer = null;
            if (_disposed || _suppressEndEvent || myGen != _playGen || _isPaused) return;
            _usingWebAudio = false;
            _activeBuffer = null;
            _activeVolumeOverride = null;
            _disconnectNodes();
            if (!_completeCtrl.isClosed) {
              _completeCtrl.add(null);
            }
          });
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
    _webAudioSourceActive = true;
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

  Future<void> _enqueuePauseResume(
    int gen,
    Future<void> Function() op,
  ) {
    final run = _pauseResumeChain.then((_) async {
      if (_disposed || gen != _pauseResumeGen) return;
      await op();
    });
    _pauseResumeChain = run.catchError((_) {});
    return run;
  }

  Future<void> pause() {
    final gen = ++_pauseResumeGen;
    final wasPaused = _isPaused;
    _isPaused = true;
    _completeDrainTimer?.cancel();
    _completeDrainTimer = null;
    _lastCheckedPosMs = null;
    _stalePosChecks = 0;
    if (_usingWebAudio) {
      if (!wasPaused && _webAudioSourceActive) {
        final ctx = _sharedCtx;
        if (ctx != null && _source != null) {
          final elapsed = (ctx.currentTime - _startedCtxTime).clamp(0.0, 3600.0);
          _playedMediaSec =
              (_playedMediaSec + elapsed * _playbackRate).clamp(0.0, _segDurationSec);
        }
      }
      _suppressEndEvent = true;
      _disconnectNodes();
      return Future<void>.value();
    }
    if (!wasPaused && _segmentTimer != null) {
      _snapshotFallbackRemaining();
    }
    _segmentTimer?.cancel();
    _segmentTimer = null;
    // Serialized with resume() so the element pause can never land
    // after a later resume and freeze a running timeline (or vice
    // versa). A superseded pause is dropped by the generation check.
    return _enqueuePauseResume(gen, () async {
      try {
        await _fallbackPlayer
            .pause()
            .timeout(const Duration(milliseconds: 800), onTimeout: () {});
      } catch (_) {}
    });
  }

  Future<void> resume() {
    if (_disposed) return Future<void>.value();
    final inFlight = _resumeInFlight;
    if (inFlight != null && !_isPaused) {
      // Single-flight: join the resume already in progress instead of
      // starting a second copy of the audio.
      return inFlight;
    }
    if (!_isPaused) return Future<void>.value();
    final gen = ++_pauseResumeGen;
    _isPaused = false;
    late final Future<void> run;
    run = _enqueuePauseResume(gen, () => _resumeNow(gen)).whenComplete(() {
      if (identical(_resumeInFlight, run)) {
        _resumeInFlight = null;
      }
    });
    _resumeInFlight = run;
    return run;
  }

  Future<void> _resumeNow(int gen) async {
    // A new deferred start may be registered while the previous one is
    // starting; start that too instead of leaving audio deferred under
    // an unpaused exam.
    var ranDeferred = false;
    while (!_disposed && gen == _pauseResumeGen && !_isPaused) {
      final deferred = _deferredStart;
      if (deferred == null) break;
      _deferredStart = null;
      ranDeferred = true;
      await deferred();
    }
    if (ranDeferred) return;
    if (_disposed || gen != _pauseResumeGen || _isPaused) return;
    if (_usingWebAudio && _activeBuffer != null) {
      if (_webAudioSourceActive) return;
      final ctx = _ensureContext();
      if (ctx != null) {
        if (ctx.state != 'running') {
          try {
            await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
          } catch (_) {}
        }
        if (_disposed || gen != _pauseResumeGen || _isPaused) return;
        if (_webAudioSourceActive) return;
        if (ctx.state == 'running') {
          final remaining = (_segDurationSec - _playedMediaSec).clamp(0.0, _segDurationSec);
          if (remaining <= 0.02) {
            _usingWebAudio = false;
            _activeBuffer = null;
            if (!_completeCtrl.isClosed) _completeCtrl.add(null);
            return;
          }
          // Continue from the paused position; never restart the stage.
          _startWebAudioBuffer(
            ctx: ctx,
            buffer: _activeBuffer!,
            startOffsetSec: _segStartOffsetSec + _playedMediaSec,
            durationSec: remaining,
            gen: _playGen,
            volumeOverride: _activeVolumeOverride,
          );
          return;
        }
      }
    }
    if (_segmentTimer != null) return;
    try {
      await _fallbackPlayer.setPlaybackRate(_playbackRate);
      await _fallbackPlayer.resume();
    } catch (_) {}
    if (!_disposed &&
        gen == _pauseResumeGen &&
        !_isPaused &&
        _segmentRemainingMs != null &&
        _segmentRemainingMs! > 0) {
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

  Future<Duration?> _startFallbackUrlSegment(
    List<String> validUrls, {
    required double safeStart,
    double? endSec,
    required int gen,
  }) async {
    for (final candidate in validUrls) {
      if (_disposed || gen != _playGen) return null;
      if (_isPaused) {
        final knownDur = (endSec != null && endSec > safeStart)
            ? Duration(milliseconds: ((endSec - safeStart) * 1000).round())
            : null;
        _lastDuration = knownDur;
        _deferredStart = () => _startFallbackUrlSegment(
              validUrls,
              safeStart: safeStart,
              endSec: endSec,
              gen: gen,
            );
        return knownDur;
      }
      var started = false;
      final targetVol = _mappedGain(_volume);
      final startPos =
          safeStart > 0 ? Duration(milliseconds: (safeStart * 1000).round()) : null;
      try {
        _usingWebAudio = false;
        await _fallbackPlayer.setVolume(startPos != null ? 0.0 : targetVol);
        await _fallbackPlayer
            .stop()
            .timeout(const Duration(milliseconds: 350), onTimeout: () {});
        if (_disposed || gen != _playGen) return null;
        if (_isPaused) {
          final knownDur = (endSec != null && endSec > safeStart)
              ? Duration(milliseconds: ((endSec - safeStart) * 1000).round())
              : null;
          _lastDuration = knownDur;
          _deferredStart = () => _startFallbackUrlSegment(
                validUrls,
                safeStart: safeStart,
                endSec: endSec,
                gen: gen,
              );
          return knownDur;
        }
        await _fallbackPlayer.play(UrlSource(candidate), position: startPos);
        started = true;
        if (_disposed || gen != _playGen) {
          try {
            await _fallbackPlayer
                .stop()
                .timeout(const Duration(milliseconds: 350), onTimeout: () {});
          } catch (_) {}
          return null;
        }
        try {
          await _fallbackPlayer.setPlaybackRate(_playbackRate);
        } catch (_) {}
        if (startPos != null) {
          // Give HTML5 <audio> a brief chance to load metadata before verifying/seeking
          try {
            await _fallbackPlayer
                .getDuration()
                .timeout(const Duration(milliseconds: 1200));
          } catch (_) {}
          if (_disposed || gen != _playGen) {
            try {
              await _fallbackPlayer
                  .stop()
                  .timeout(const Duration(milliseconds: 350), onTimeout: () {});
            } catch (_) {}
            return null;
          }
          var needsSeek = true;
          try {
            final pos = await _fallbackPlayer
                .getCurrentPosition()
                .timeout(const Duration(milliseconds: 400));
            if (pos != null &&
                (pos - startPos).abs() <= const Duration(milliseconds: 250)) {
              needsSeek = false;
            }
          } catch (_) {}
          if (needsSeek) {
            try {
              await _fallbackPlayer
                  .seek(startPos)
                  .timeout(const Duration(milliseconds: 1800));
            } catch (_) {}
          }
        }
        if (_disposed || gen != _playGen) {
          try {
            await _fallbackPlayer
                .stop()
                .timeout(const Duration(milliseconds: 350), onTimeout: () {});
          } catch (_) {}
          return null;
        }
        if (endSec != null && endSec > safeStart) {
          final dur = Duration(milliseconds: ((endSec - safeStart) * 1000).round());
          final targetEndMs = (endSec * 1000).round();
          _lastDuration = dur;
          if (_isPaused) {
            _segmentRemainingMs = dur.inMilliseconds;
            _segmentStartAt = null;
            _segmentEndMs = targetEndMs;
            _segmentExtendedMs = 0;
            try {
              await _fallbackPlayer
                  .pause()
                  .timeout(const Duration(milliseconds: 800), onTimeout: () {});
            } catch (_) {}
            return dur;
          }
          var initialRemMs = dur.inMilliseconds;
          final startMs = (safeStart * 1000).round();
          Duration? curPos;
          try {
            curPos = await _fallbackPlayer
                .getCurrentPosition()
                .timeout(const Duration(milliseconds: 150));
          } catch (_) {}
          if (_disposed || gen != _playGen) {
            try {
              await _fallbackPlayer
                  .stop()
                  .timeout(const Duration(milliseconds: 350), onTimeout: () {});
            } catch (_) {}
            return null;
          }
          if (curPos != null &&
              curPos.inMilliseconds >= startMs - 2000 &&
              curPos.inMilliseconds < targetEndMs) {
            initialRemMs = (targetEndMs - curPos.inMilliseconds)
                .clamp(100, dur.inMilliseconds + 2000);
          }
          _segmentExtendedMs = 0;
          _lastCheckedPosMs = null;
          _stalePosChecks = 0;
          _scheduleFallbackTimer(gen, initialRemMs, endMediaMs: targetEndMs);
          return dur;
        }
        _lastDuration = await _fallbackPlayer.getDuration();
        if (_isPaused) {
          try {
            await _fallbackPlayer
                .pause()
                .timeout(const Duration(milliseconds: 800), onTimeout: () {});
          } catch (_) {}
        }
        return _lastDuration;
      } catch (_) {
        continue;
      } finally {
        if (started && !_disposed && gen == _playGen) {
          try {
            await _fallbackPlayer.setVolume(targetVol);
          } catch (_) {}
        }
      }
    }
    return null;
  }

  /// Plays an exact `[startSec, endSec]` segment from the first reachable URL in [urls].
  Future<Duration?> playUrlSegment(
    List<String> urls, {
    double startSec = 0,
    double? endSec,
  }) async {
    if (_disposed) return null;
    final gen = ++_playGen;
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = false;
    final safeStart = startSec < 0 ? 0.0 : startSec;

    final ctx = _ensureContext();
    if (ctx != null) {
      if (ctx.state != 'running') {
        try {
          await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
        } catch (_) {}
      }
      if (_disposed || gen != _playGen) return null;
      if (ctx.state == 'running') {
        final buffer = await _loadOrDecodeUrls(urls);
        if (_disposed || gen != _playGen) return null;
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

          if (_isPaused) {
            _usingWebAudio = true;
            _suppressEndEvent = true;
            _deferredStart = () async {
              if (_disposed || gen != _playGen || _activeBuffer == null) return;
              final c = _ensureContext();
              if (c == null) return;
              if (c.state != 'running') {
                try {
                  await c.resume().toDart.timeout(const Duration(milliseconds: 400));
                } catch (_) {}
              }
              if (_disposed || gen != _playGen || _isPaused) return;
              _startWebAudioBuffer(
                ctx: c,
                buffer: _activeBuffer!,
                startOffsetSec: clampedStart,
                durationSec: segDur,
                gen: gen,
              );
            };
            return _lastDuration;
          }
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
    return _startFallbackUrlSegment(
      validUrls,
      safeStart: safeStart,
      endSec: endSec,
      gen: gen,
    );
  }

  Future<Duration?> _startFallbackBytes(
    Uint8List bytes, {
    required String mimeType,
    required int gen,
    bool withTimeouts = false,
    double? volumeOverride,
  }) async {
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startFallbackBytes(
            bytes,
            mimeType: mimeType,
            gen: gen,
            withTimeouts: withTimeouts,
            volumeOverride: volumeOverride,
          );
      return _lastDuration;
    }
    _usingWebAudio = false;
    await _fallbackPlayer.setVolume(_mappedGain(volumeOverride ?? _volume));
    await _fallbackPlayer.stop();
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startFallbackBytes(
            bytes,
            mimeType: mimeType,
            gen: gen,
            withTimeouts: withTimeouts,
            volumeOverride: volumeOverride,
          );
      return _lastDuration;
    }
    if (withTimeouts) {
      await _fallbackPlayer
          .play(BytesSource(bytes, mimeType: mimeType))
          .timeout(const Duration(seconds: 6));
    } else {
      await _fallbackPlayer.play(BytesSource(bytes, mimeType: mimeType));
    }
    if (_disposed || gen != _playGen) {
      try {
        await _fallbackPlayer
            .stop()
            .timeout(const Duration(milliseconds: 350), onTimeout: () {});
      } catch (_) {}
      return null;
    }
    try {
      final rateFuture = _fallbackPlayer.setPlaybackRate(_playbackRate);
      if (withTimeouts) {
        await rateFuture.timeout(const Duration(seconds: 2));
      } else {
        await rateFuture;
      }
    } catch (_) {}
    if (_isPaused) {
      try {
        await _fallbackPlayer
            .pause()
            .timeout(const Duration(milliseconds: 800), onTimeout: () {});
      } catch (_) {}
    }
    if (withTimeouts) {
      _lastDuration = await _fallbackPlayer
          .getDuration()
          .timeout(const Duration(seconds: 3), onTimeout: () => null);
    } else {
      _lastDuration = await _fallbackPlayer.getDuration();
    }
    if (_isPaused) {
      try {
        await _fallbackPlayer
            .pause()
            .timeout(const Duration(milliseconds: 800), onTimeout: () {});
      } catch (_) {}
    }
    return _lastDuration;
  }

  /// Plays a crisp exam "beep" WAV via Web Audio API with decoded-buffer caching,
  /// ignoring playback rate overrides and preserving the player's normal volume.
  Future<Duration?> playBeep(Uint8List wavBytes, {double? volume}) async {
    if (_disposed || wavBytes.isEmpty) return null;
    final gen = ++_playGen;
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = true;
    _playbackRate = 1.0;
    final effectiveVol = (volume ?? _volume).clamp(0.0, 1.0);

    final ctx = _ensureContext();
    if (ctx != null) {
      try {
        if (ctx.state != 'running') {
          try {
            await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
          } catch (_) {}
        }
        if (_disposed || gen != _playGen) return null;
        if (ctx.state == 'running') {
          web.AudioBuffer buffer;
          if (_beepBuffer != null && _beepBufferLen == wavBytes.length) {
            buffer = _beepBuffer!;
          } else {
            final copied = Uint8List.fromList(wavBytes);
            buffer = await ctx
                .decodeAudioData(copied.buffer.toJS)
                .toDart
                .timeout(const Duration(seconds: 8));
            _beepBuffer = buffer;
            _beepBufferLen = wavBytes.length;
          }
          if (_disposed || gen != _playGen) return null;

          _activeBuffer = buffer;
          _activeVolumeOverride = effectiveVol;
          _segStartOffsetSec = 0.0;
          _segDurationSec = buffer.duration;
          _playedMediaSec = 0.0;
          _lastDuration = Duration(milliseconds: (buffer.duration * 1000).round());

          if (_isPaused) {
            _usingWebAudio = true;
            _suppressEndEvent = true;
            return _lastDuration;
          }
          _startWebAudioBuffer(
            ctx: ctx,
            buffer: buffer,
            startOffsetSec: 0.0,
            durationSec: buffer.duration,
            gen: gen,
            volumeOverride: effectiveVol,
          );
          return _lastDuration;
        }
      } catch (_) {
        _disconnectNodes();
      }
    }

    if (_disposed || gen != _playGen) return null;
    try {
      return await _startFallbackBytes(
        wavBytes,
        mimeType: 'audio/wav',
        gen: gen,
        withTimeouts: true,
        volumeOverride: effectiveVol,
      );
    } catch (_) {
      return null;
    }
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    if (_disposed) return null;
    final gen = ++_playGen;
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = false;

    // When playback rate != 1.0 (e.g. soundcheck 0.93x / official prompts 1.08x), prefer
    // audioplayers HTML5 <audio> path first so browsers preserve natural pitch.
    if ((_playbackRate - 1.0).abs() > 0.01) {
      try {
        return await _startFallbackBytes(
          bytes,
          mimeType: mimeType,
          gen: gen,
          withTimeouts: true,
        );
      } catch (_) {
        if (_disposed || gen != _playGen) return null;
      }
    }

    final ctx = _ensureContext();
    if (ctx != null) {
      try {
        if (ctx.state != 'running') {
          try {
            await ctx.resume().toDart.timeout(const Duration(milliseconds: 400));
          } catch (_) {}
        }
        if (_disposed || gen != _playGen) return null;
        if (ctx.state == 'running') {
          // Copy bytes before decodeAudioData because browsers detach the transferred ArrayBuffer.
          final copied = Uint8List.fromList(bytes);
          final buffer = await ctx
              .decodeAudioData(copied.buffer.toJS)
              .toDart
              .timeout(const Duration(seconds: 8));
          if (_disposed || gen != _playGen) return null;

          _activeBuffer = buffer;
          _segStartOffsetSec = 0.0;
          _segDurationSec = buffer.duration;
          _playedMediaSec = 0.0;
          _lastDuration = Duration(milliseconds: (buffer.duration * 1000).round());

          if (_isPaused) {
            _usingWebAudio = true;
            _suppressEndEvent = true;
            _deferredStart = () async {
              if (_disposed || gen != _playGen || _activeBuffer == null) return;
              final c = _ensureContext();
              if (c == null) return;
              if (c.state != 'running') {
                try {
                  await c.resume().toDart.timeout(const Duration(milliseconds: 400));
                } catch (_) {}
              }
              if (_disposed || gen != _playGen || _isPaused) return;
              _startWebAudioBuffer(
                ctx: c,
                buffer: _activeBuffer!,
                startOffsetSec: 0.0,
                durationSec: _segDurationSec,
                gen: gen,
              );
            };
            return _lastDuration;
          }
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

    if (_disposed || gen != _playGen) return null;
    try {
      return await _startFallbackBytes(
        bytes,
        mimeType: mimeType,
        gen: gen,
      );
    } catch (_) {
      return null;
    }
  }

  Future<Duration?> getDuration() async => _lastDuration;

  void _disconnectNodes() {
    _webAudioSourceActive = false;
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

  Future<void> _stopUnderlyingPlayer({required bool keepPaused}) async {
    if (!keepPaused) {
      _isPaused = false;
    }
    _deferredStart = null;
    _usingWebAudio = false;
    _suppressEndEvent = true;
    _activeBuffer = null;
    _activeVolumeOverride = null;
    _playedMediaSec = 0.0;
    _segDurationSec = 0.0;
    _segmentRemainingMs = null;
    _segmentStartAt = null;
    _segmentEndMs = null;
    _segmentExtendedMs = 0;
    _lastCheckedPosMs = null;
    _stalePosChecks = 0;
    _isBeepPlayback = false;
    _segmentTimer?.cancel();
    _segmentTimer = null;
    _completeDrainTimer?.cancel();
    _completeDrainTimer = null;
    _disconnectNodes();
    try {
      await _fallbackPlayer
          .stop()
          .timeout(const Duration(milliseconds: 350), onTimeout: () {});
    } catch (_) {}
  }

  Future<void> stop() async {
    _playGen += 1;
    _pauseResumeGen += 1;
    await _stopUnderlyingPlayer(keepPaused: false);
  }

  Future<void> seek(Duration position) async {
    if (_disposed) return;
    final targetSec = (position.inMilliseconds < 0 ? 0 : position.inMilliseconds) / 1000.0;
    if (_usingWebAudio && _activeBuffer != null) {
      final clamped = targetSec.clamp(0.0, _segDurationSec);
      _playedMediaSec = clamped;
      if (!_positionCtrl.isClosed) {
        _positionCtrl.add(Duration(milliseconds: (clamped * 1000).round()));
      }
      if (!_isPaused) {
        final ctx = _ensureContext();
        if (ctx != null && ctx.state == 'running') {
          final remaining = (_segDurationSec - clamped).clamp(0.02, _segDurationSec);
          _disconnectNodes();
          _startWebAudioBuffer(
            ctx: ctx,
            buffer: _activeBuffer!,
            startOffsetSec: _segStartOffsetSec + clamped,
            durationSec: remaining,
            gen: _playGen,
            volumeOverride: _activeVolumeOverride,
          );
        }
      }
      return;
    }
    try {
      await _fallbackPlayer.seek(Duration(milliseconds: (_segStartOffsetSec * 1000).round() + position.inMilliseconds));
    } catch (_) {}
    if (!_positionCtrl.isClosed) {
      _positionCtrl.add(position);
    }
  }

  Future<void> dispose() async {
    _disposed = true;
    _deferredStart = null;
    _positionTicker?.cancel();
    _positionTicker = null;
    await stop();
    await _fallbackCompleteSub?.cancel();
    await _fallbackPositionSub?.cancel();
    if (!_completeCtrl.isClosed) {
      await _completeCtrl.close();
    }
    if (!_positionCtrl.isClosed) {
      await _positionCtrl.close();
    }
    try {
      await _fallbackPlayer.dispose();
    } catch (_) {}
  }
}
