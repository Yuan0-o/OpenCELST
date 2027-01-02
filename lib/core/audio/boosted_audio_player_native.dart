import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;

import '../storage/portable_paths.dart';
import 'pcm_wav_utils.dart';
import 'volume_curve.dart';

bool _globalConfigured = false;

/// No-op on native platforms (gesture unlocking is Web-only).
void unlockAudioOnUserGesture() {}

/// Configures loud speakerphone routing on Android and iOS.
/// Safely swallows errors in headless test environments.
Future<void> configureGlobalAudioContext() async {
  try {
    await AudioPlayer.global.setAudioContext(
      AudioContext(
        android: const AudioContextAndroid(
          isSpeakerphoneOn: true,
          stayAwake: true,
          contentType: AndroidContentType.speech,
          usageType: AndroidUsageType.media,
          audioFocus: AndroidAudioFocus.gain,
        ),
        iOS: AudioContextIOS(
          category: AVAudioSessionCategory.playAndRecord,
          options: const {
            AVAudioSessionOptions.defaultToSpeaker,
            AVAudioSessionOptions.mixWithOthers,
          },
        ),
      ),
    );
    _globalConfigured = true;
  } catch (_) {}
}

/// Native audio player wrapper with global speakerphone routing, 2.0x WAV boost,
/// and cached remote URL segment playback (for real exam Part B / Part C M4A files).
class BoostedAudioPlayer {
  static File? _cachedBeepFile;
  static String? _cachedBeepDigest;

  AudioPlayer? _player;
  final StreamController<void> _completeCtrl = StreamController<void>.broadcast();
  final StreamController<Duration> _positionCtrl = StreamController<Duration>.broadcast();
  StreamSubscription<void>? _nativeCompleteSub;
  StreamSubscription<Duration>? _nativePositionSub;
  final Map<String, Future<File?>> _inFlightDownloads = {};
  Timer? _segmentTimer;
  Timer? _completeDrainTimer;
  Timer? _contextTimer;
  Completer<void>? _contextCompleter;
  int _playGen = 0;
  double _volume = 1.0;
  double _playbackRate = 1.0;
  bool _isPaused = false;
  bool _disposed = false;
  bool _needsContextReassert = false;
  Future<void> Function()? _deferredStart;
  int? _segmentRemainingMs;
  DateTime? _segmentStartAt;
  int? _segmentEndMs;
  int _segmentStartMediaMs = 0;
  Duration? _lastDuration;
  int _segmentExtendedMs = 0;
  int? _lastCheckedPosMs;
  int _stalePosChecks = 0;
  bool _isBeepPlayback = false;

  bool get isPaused => _isPaused;
  Duration? get currentDuration => _lastDuration;
  Stream<Duration> get onPositionChanged => _positionCtrl.stream;

  /// Pause/resume single-flight state, mirroring the Web player: every
  /// pause/resume/stop bumps [_pauseResumeGen], operations run
  /// serialized on [_pauseResumeChain], and a superseded operation
  /// drops out instead of landing late on the newer transition.
  int _pauseResumeGen = 0;
  Future<void> _pauseResumeChain = Future<void>.value();
  Future<void>? _resumeInFlight;

  BoostedAudioPlayer();

  AudioPlayer _ensurePlayer() {
    final existing = _player;
    if (existing != null) return existing;
    final p = AudioPlayer();
    _player = p;
    _nativePositionSub = p.onPositionChanged.listen((pos) {
      if (_disposed) return;
      final relMs = pos.inMilliseconds - _segmentStartMediaMs;
      if (!_positionCtrl.isClosed) {
        _positionCtrl.add(Duration(milliseconds: relMs < 0 ? 0 : relMs));
      }
    });
    _nativeCompleteSub = p.onPlayerComplete.listen((_) {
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
    return p;
  }

  Stream<void> get onPlayerComplete => _completeCtrl.stream;

  /// Marks native audio session routing dirty (e.g. right after microphone recording stops)
  /// so the next playback re-asserts speakerphone routing before starting audio.
  void markAudioSessionDirty() {
    _needsContextReassert = true;
  }

  Future<void> _restoreVolumeReliable(AudioPlayer player, double targetVol) async {
    for (var attempt = 0; attempt < 2; attempt++) {
      try {
        await player
            .setVolume(targetVol)
            .timeout(const Duration(milliseconds: 1000));
        return;
      } catch (_) {
        if (attempt == 0) {
          await Future<void>.delayed(const Duration(milliseconds: 80));
        }
      }
    }
  }

  void _scheduleSegmentTimer(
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
      unawaited(_completeSegmentIfReached(gen));
    });
  }

  Future<void> _completeSegmentIfReached(int gen) async {
    if (_disposed || gen != _playGen || _isPaused) return;
    final targetEndMs = _segmentEndMs;
    final p = _player;
    if (targetEndMs != null && _segmentExtendedMs < 6000 && p != null) {
      Duration? pos;
      try {
        pos = await p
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
            _scheduleSegmentTimer(gen, shortfall, endMediaMs: targetEndMs);
            return;
          }
        }
      } else if (pos == null && _stalePosChecks < 2) {
        _stalePosChecks += 1;
        final remainingBudget = 6000 - _segmentExtendedMs;
        if (remainingBudget >= 100) {
          final step = 250.clamp(100, remainingBudget);
          _segmentExtendedMs += step;
          _scheduleSegmentTimer(gen, step, endMediaMs: targetEndMs);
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
    if (p != null) {
      unawaited(p.stop().timeout(const Duration(milliseconds: 200)).catchError((_) {}));
    }
    if (!_completeCtrl.isClosed) {
      _completeCtrl.add(null);
    }
  }

  void _snapshotSegmentRemaining() {
    final rem = _segmentRemainingMs;
    final start = _segmentStartAt;
    if (rem == null || start == null) return;
    final elapsedMediaMs = (DateTime.now().difference(start).inMilliseconds * _playbackRate).round();
    _segmentRemainingMs = (rem - elapsedMediaMs).clamp(0, 600000);
    _segmentStartAt = DateTime.now();
  }

  Future<void> setVolume(double v) async {
    _volume = v.clamp(0.0, 1.0);
    final player = _player;
    if (player == null) return;
    try {
      await player
          .setVolume(perceptualPlaybackGain(_volume))
          .timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }

  Future<void> setPlaybackRate(double rate) async {
    final clamped = rate.clamp(0.5, 2.5);
    if ((clamped - _playbackRate).abs() < 0.001) return;
    if (_segmentTimer != null && !_isPaused) {
      _snapshotSegmentRemaining();
    }
    _playbackRate = clamped;
    final player = _player;
    if (player != null) {
      try {
        await player
            .setPlaybackRate(_playbackRate)
            .timeout(const Duration(milliseconds: 200));
      } catch (_) {}
    }
    if (_segmentRemainingMs != null && !_isPaused) {
      _scheduleSegmentTimer(_playGen, _segmentRemainingMs!);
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
    if (!wasPaused && _segmentTimer != null) {
      _snapshotSegmentRemaining();
    }
    _segmentTimer?.cancel();
    _segmentTimer = null;
    _completeDrainTimer?.cancel();
    _completeDrainTimer = null;
    _lastCheckedPosMs = null;
    _stalePosChecks = 0;
    _cancelContextTimer();
    final player = _player;
    if (player == null) return Future<void>.value();
    return _enqueuePauseResume(gen, () async {
      try {
        await player.pause().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
    });
  }

  Future<void> resume() {
    if (_disposed) return Future<void>.value();
    final inFlight = _resumeInFlight;
    if (inFlight != null && !_isPaused) {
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
    if (_segmentTimer != null) return;
    final player = _player;
    if (player != null) {
      try {
        await player
            .setPlaybackRate(_playbackRate)
            .timeout(const Duration(milliseconds: 400));
        if (_disposed || gen != _pauseResumeGen || _isPaused) return;
        await player.resume().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
    }
    if (!_disposed &&
        gen == _pauseResumeGen &&
        !_isPaused &&
        _segmentRemainingMs != null &&
        _segmentRemainingMs! > 0) {
      _scheduleSegmentTimer(_playGen, _segmentRemainingMs!);
    }
  }

  Future<File?> _ensureCachedFile(List<String> urls) async {
    final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    if (validUrls.isEmpty) return null;
    final key = sha256.convert(utf8.encode(validUrls.first)).toString().substring(0, 16);
    final ext = validUrls.first.toLowerCase().contains('.mp3') ? 'mp3' : 'm4a';
    final tmpDir = PortablePaths.resolveTempDir('opencelst_audio_tmp');
    final target = File('${tmpDir.path}${Platform.pathSeparator}opencelst_audio_$key.$ext');

    try {
      if (await target.exists() && (await target.length()) > 10 * 1024) {
        return target;
      }
    } catch (_) {}

    final pending = _inFlightDownloads[key];
    if (pending != null) return pending;

    final task = () async {
      for (final raw in validUrls) {
        final uri = Uri.tryParse(raw);
        if (uri == null || !uri.hasScheme) continue;
        try {
          final resp = await http.get(uri).timeout(const Duration(seconds: 30));
          if (resp.statusCode == 200 && resp.bodyBytes.length > 10 * 1024) {
            final part = File('${target.path}.part');
            await part.writeAsBytes(resp.bodyBytes, flush: true);
            await part.rename(target.path);
            return target;
          }
        } catch (_) {}
      }
      return null;
    }();

    _inFlightDownloads[key] = task;
    try {
      return await task;
    } finally {
      _inFlightDownloads.remove(key);
    }
  }

  /// Downloads and caches the first reachable remote audio URL in system temp.
  Future<void> prefetchUrls(List<String> urls) async {
    if (urls.isEmpty) return;
    await _ensureCachedFile(urls);
  }

  Future<Duration?> _startNativeUrlSegment({
    required File? file,
    required List<String> urls,
    required double safeStart,
    double? endSec,
    required int gen,
  }) async {
    if (_disposed || gen != _playGen) return null;
    final knownDur = (endSec != null && endSec > safeStart)
        ? Duration(milliseconds: ((endSec - safeStart) * 1000).round())
        : null;
    if (_isPaused) {
      _deferredStart = () => _startNativeUrlSegment(
            file: file,
            urls: urls,
            safeStart: safeStart,
            endSec: endSec,
            gen: gen,
          );
      return knownDur;
    }

    final player = _ensurePlayer();
    _isBeepPlayback = false;
    _segmentStartMediaMs = (safeStart * 1000).round();
    _lastDuration = knownDur;
    _lastCheckedPosMs = null;
    _stalePosChecks = 0;
    final targetVol = perceptualPlaybackGain(_volume);
    final startPos =
        safeStart > 0 ? Duration(milliseconds: (safeStart * 1000).round()) : null;
    try {
      await player
          .setVolume(startPos != null ? 0.0 : targetVol)
          .timeout(const Duration(milliseconds: 400));
    } catch (_) {}
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startNativeUrlSegment(
            file: file,
            urls: urls,
            safeStart: safeStart,
            endSec: endSec,
            gen: gen,
          );
      return knownDur;
    }
    var started = false;
    try {
      if (file != null) {
        await player.play(DeviceFileSource(file.path), position: startPos);
        started = true;
      } else {
        final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
        if (validUrls.isEmpty) return null;
        for (final u in validUrls) {
          if (_disposed || gen != _playGen) return null;
          if (_isPaused) {
            _deferredStart = () => _startNativeUrlSegment(
                  file: file,
                  urls: urls,
                  safeStart: safeStart,
                  endSec: endSec,
                  gen: gen,
                );
            return knownDur;
          }
          try {
            await player.play(UrlSource(u), position: startPos);
            started = true;
            break;
          } catch (_) {
            continue;
          }
        }
      }
      if (!started) return null;

      if (_disposed || gen != _playGen) {
        try {
          await player.stop().timeout(const Duration(milliseconds: 200));
        } catch (_) {}
        return null;
      }
      if (_isPaused) {
        _segmentRemainingMs = knownDur?.inMilliseconds;
        _segmentStartAt = null;
        _segmentEndMs =
            (endSec != null && endSec > safeStart) ? (endSec * 1000).round() : null;
        _segmentExtendedMs = 0;
        try {
          await player.pause().timeout(const Duration(milliseconds: 800));
        } catch (_) {}
        return knownDur;
      }
      try {
        await player
            .setPlaybackRate(_playbackRate)
            .timeout(const Duration(milliseconds: 500));
      } catch (_) {}
      if (_disposed || gen != _playGen) {
        try {
          await player.stop().timeout(const Duration(milliseconds: 200));
        } catch (_) {}
        return null;
      }
      if (_isPaused) {
        _segmentRemainingMs = knownDur?.inMilliseconds;
        _segmentStartAt = null;
        _segmentEndMs =
            (endSec != null && endSec > safeStart) ? (endSec * 1000).round() : null;
        _segmentExtendedMs = 0;
        try {
          await player.pause().timeout(const Duration(milliseconds: 800));
        } catch (_) {}
        return knownDur;
      }
      if (startPos != null) {
        var needsSeek = true;
        try {
          final pos = await player
              .getCurrentPosition()
              .timeout(const Duration(milliseconds: 400));
          if (pos != null &&
              (pos - startPos).abs() <= const Duration(milliseconds: 250)) {
            needsSeek = false;
          }
        } catch (_) {}
        if (needsSeek) {
          try {
            await player
                .seek(startPos)
                .timeout(const Duration(milliseconds: 2500));
          } catch (_) {}
        }
        if (_disposed || gen != _playGen) {
          try {
            await player.stop().timeout(const Duration(milliseconds: 200));
          } catch (_) {}
          return null;
        }
      }
    } catch (_) {
      return null;
    } finally {
      if (started && !_disposed && gen == _playGen) {
        await _restoreVolumeReliable(player, targetVol);
      }
    }

    if (_disposed || gen != _playGen) {
      try {
        await player.stop().timeout(const Duration(milliseconds: 200));
      } catch (_) {}
      return null;
    }
    if (knownDur != null) {
      if (_isPaused) {
        _segmentRemainingMs = knownDur.inMilliseconds;
        _segmentStartAt = null;
        _segmentEndMs =
            (endSec != null && endSec > safeStart) ? (endSec * 1000).round() : null;
        _segmentExtendedMs = 0;
        try {
          await player.pause().timeout(const Duration(milliseconds: 800));
        } catch (_) {}
        return knownDur;
      }
      var initialRemMs = knownDur.inMilliseconds;
      int? targetEndMs;
      if (endSec != null && endSec > safeStart) {
        targetEndMs = (endSec * 1000).round();
        final startMs = (safeStart * 1000).round();
        Duration? curPos;
        try {
          curPos = await player
              .getCurrentPosition()
              .timeout(const Duration(milliseconds: 150));
        } catch (_) {}
        if (_disposed || gen != _playGen) {
          try {
            await player.stop().timeout(const Duration(milliseconds: 200));
          } catch (_) {}
          return null;
        }
        if (curPos != null &&
            curPos.inMilliseconds >= startMs - 2000 &&
            curPos.inMilliseconds < targetEndMs) {
          initialRemMs = (targetEndMs - curPos.inMilliseconds)
              .clamp(100, knownDur.inMilliseconds + 2000);
        }
      }
      _segmentExtendedMs = 0;
      _lastCheckedPosMs = null;
      _stalePosChecks = 0;
      _scheduleSegmentTimer(gen, initialRemMs, endMediaMs: targetEndMs);
      return knownDur;
    }
    if (_isPaused) {
      try {
        await player.pause().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
      return null;
    }
    try {
      final dur = await player.getDuration().timeout(const Duration(milliseconds: 1500));
      if (dur != null && dur > Duration.zero) {
        _lastDuration = dur;
      }
      if (_isPaused) {
        try {
          await player.pause().timeout(const Duration(milliseconds: 800));
        } catch (_) {}
      }
      return dur;
    } catch (_) {
      return null;
    }
  }

  /// Plays an exact `[startSec, endSec]` segment from the first reachable URL in [urls].
  Future<Duration?> playUrlSegment(
    List<String> urls, {
    double startSec = 0,
    double? endSec,
  }) async {
    if (_disposed) return null;
    final gen = ++_playGen;
    if (!_globalConfigured) {
      await configureGlobalAudioContext();
      _needsContextReassert = false;
      if (_disposed || gen != _playGen) return null;
    } else if (_needsContextReassert) {
      await _configureGlobalContextBounded();
      _needsContextReassert = false;
      if (_disposed || gen != _playGen) return null;
    }
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = false;
    final safeStart = startSec < 0 ? 0.0 : startSec;

    final file = await _ensureCachedFile(urls);
    if (_disposed || gen != _playGen) return null;

    return _startNativeUrlSegment(
      file: file,
      urls: urls,
      safeStart: safeStart,
      endSec: endSec,
      gen: gen,
    );
  }

  Future<Duration?> _startNativeBytes(
    Uint8List playData, {
    required String mimeType,
    required int gen,
  }) async {
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startNativeBytes(
            playData,
            mimeType: mimeType,
            gen: gen,
          );
      return null;
    }
    final player = _ensurePlayer();
    _segmentStartMediaMs = 0;
    _lastDuration = null;
    try {
      await player
          .setVolume(perceptualPlaybackGain(_volume))
          .timeout(const Duration(milliseconds: 200));
    } catch (_) {}
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startNativeBytes(
            playData,
            mimeType: mimeType,
            gen: gen,
          );
      return null;
    }
    try {
      await player.play(BytesSource(playData, mimeType: mimeType));
    } catch (_) {
      return null;
    }
    if (_disposed || gen != _playGen) {
      try {
        await player.stop().timeout(const Duration(milliseconds: 200));
      } catch (_) {}
      return null;
    }
    if (_isPaused) {
      try {
        await player.pause().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
      return null;
    }
    try {
      await player
          .setPlaybackRate(_playbackRate)
          .timeout(const Duration(milliseconds: 200));
    } catch (_) {}
    if (_disposed || gen != _playGen) {
      try {
        await player.stop().timeout(const Duration(milliseconds: 200));
      } catch (_) {}
      return null;
    }
    if (_isPaused) {
      try {
        await player.pause().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
      return null;
    }
    try {
      final dur = await player.getDuration().timeout(const Duration(milliseconds: 200));
      if (dur != null && dur > Duration.zero) {
        _lastDuration = dur;
      }
      if (_isPaused) {
        try {
          await player.pause().timeout(const Duration(milliseconds: 800));
        } catch (_) {}
      }
      return dur;
    } catch (_) {
      return null;
    }
  }

  Future<File?> _ensureCachedBeepFile(Uint8List playData) async {
    try {
      final digest = sha256.convert(playData).toString().substring(0, 16);
      final cached = _cachedBeepFile;
      if (cached != null && _cachedBeepDigest == digest && await cached.exists()) {
        return cached;
      }
      final tmpDir = PortablePaths.resolveTempDir('opencelst_audio_tmp');
      final target = File('${tmpDir.path}${Platform.pathSeparator}opencelst_beep_$digest.wav');
      if (await target.exists() && await target.length() == playData.length) {
        _cachedBeepFile = target;
        _cachedBeepDigest = digest;
        return target;
      }
      final part = File('${target.path}.part');
      await part.writeAsBytes(playData, flush: true);
      await part.rename(target.path);
      _cachedBeepFile = target;
      _cachedBeepDigest = digest;
      return target;
    } catch (_) {
      return null;
    }
  }

  Future<Duration?> _startNativeBeep(
    Uint8List playData, {
    required File? cachedFile,
    required double volume,
    required Duration expectedDur,
    required int gen,
  }) async {
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startNativeBeep(
            playData,
            cachedFile: cachedFile,
            volume: volume,
            expectedDur: expectedDur,
            gen: gen,
          );
      return expectedDur;
    }
    final player = _ensurePlayer();
    _segmentStartMediaMs = 0;
    _lastDuration = null;
    try {
      await player
          .setVolume(perceptualPlaybackGain(volume))
          .timeout(const Duration(milliseconds: 200));
    } catch (_) {}
    if (_disposed || gen != _playGen) return null;
    try {
      await player
          .setPlaybackRate(1.0)
          .timeout(const Duration(milliseconds: 200));
    } catch (_) {}
    if (_disposed || gen != _playGen) return null;
    if (_isPaused) {
      _deferredStart = () => _startNativeBeep(
            playData,
            cachedFile: cachedFile,
            volume: volume,
            expectedDur: expectedDur,
            gen: gen,
          );
      return expectedDur;
    }
    var started = false;
    if (cachedFile != null) {
      try {
        await player.play(DeviceFileSource(cachedFile.path));
        started = true;
      } catch (_) {}
    }
    if (!started) {
      try {
        await player.play(BytesSource(playData, mimeType: 'audio/wav'));
        started = true;
      } catch (_) {
        return null;
      }
    }
    if (_disposed || gen != _playGen) {
      try {
        await player.stop().timeout(const Duration(milliseconds: 200));
      } catch (_) {}
      return null;
    }
    if (_isPaused) {
      try {
        await player.pause().timeout(const Duration(milliseconds: 800));
      } catch (_) {}
      return expectedDur;
    }
    return expectedDur;
  }

  void _cancelContextTimer() {
    _contextTimer?.cancel();
    _contextTimer = null;
    final completer = _contextCompleter;
    _contextCompleter = null;
    if (completer != null && !completer.isCompleted) {
      completer.complete();
    }
  }

  Future<void> _configureGlobalContextBounded() async {
    _cancelContextTimer();
    final completer = Completer<void>();
    _contextCompleter = completer;
    _contextTimer = Timer(const Duration(milliseconds: 250), () {
      _contextTimer = null;
      if (identical(_contextCompleter, completer)) _contextCompleter = null;
      if (!completer.isCompleted) completer.complete();
    });
    unawaited(
      configureGlobalAudioContext().whenComplete(() {
        if (identical(_contextCompleter, completer)) {
          _contextTimer?.cancel();
          _contextTimer = null;
          _contextCompleter = null;
        }
        if (!completer.isCompleted) completer.complete();
      }),
    );
    await completer.future;
  }

  /// Plays a crisp exam "beep" WAV immediately with speakerphone context re-asserted
  /// and cached temp file fallback, without overwriting the player's normal volume.
  Future<Duration?> playBeep(Uint8List wavBytes, {double? volume}) async {
    if (_disposed || wavBytes.isEmpty) return null;
    final gen = ++_playGen;
    try {
      await _configureGlobalContextBounded();
      _needsContextReassert = false;
    } catch (_) {}
    if (_disposed || gen != _playGen) return null;
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = true;
    _playbackRate = 1.0;
    final effectiveVol = (volume ?? _volume).clamp(0.0, 1.0);
    Uint8List playData = wavBytes;
    var estimatedMs = 460;
    if (wavBytes.length > 44) {
      final pcm = stripWavHeader(wavBytes);
      if (pcm.isNotEmpty) {
        estimatedMs = (pcm.length * 1000) ~/ 32000;
        playData = wrapPcm16kMonoAsWav(applyPcmGain(pcm, 2.0));
      }
    }
    final expectedDur = Duration(milliseconds: estimatedMs.clamp(100, 3000));
    final cachedFile = await _ensureCachedBeepFile(playData);
    if (_disposed || gen != _playGen) return null;
    return _startNativeBeep(
      playData,
      cachedFile: cachedFile,
      volume: effectiveVol,
      expectedDur: expectedDur,
      gen: gen,
    );
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    if (_disposed) return null;
    final gen = ++_playGen;
    if (!_globalConfigured) {
      await configureGlobalAudioContext();
      _needsContextReassert = false;
      if (_disposed || gen != _playGen) return null;
    } else if (_needsContextReassert) {
      await _configureGlobalContextBounded();
      _needsContextReassert = false;
      if (_disposed || gen != _playGen) return null;
    }
    await _stopUnderlyingPlayer(keepPaused: true);
    if (_disposed || gen != _playGen) return null;
    _isBeepPlayback = false;
    Uint8List playData = bytes;
    if (mimeType == 'audio/wav' && bytes.length > 44) {
      final pcm = stripWavHeader(bytes);
      if (pcm.isNotEmpty) {
        playData = wrapPcm16kMonoAsWav(applyPcmGain(pcm, 2.0));
      }
    }
    return _startNativeBytes(
      playData,
      mimeType: mimeType,
      gen: gen,
    );
  }

  Future<void> seek(Duration position) async {
    final player = _player;
    if (player == null || _disposed) return;
    final targetMs = position.inMilliseconds < 0 ? 0 : position.inMilliseconds;
    final absPos = Duration(milliseconds: _segmentStartMediaMs + targetMs);
    try {
      await player.seek(absPos).timeout(const Duration(milliseconds: 1200));
    } catch (_) {}
    if (_segmentEndMs != null) {
      final rem = (_segmentEndMs! - absPos.inMilliseconds).clamp(0, 600000);
      _segmentRemainingMs = rem;
      if (!_isPaused && rem > 0) {
        _scheduleSegmentTimer(_playGen, rem, endMediaMs: _segmentEndMs);
      }
    }
    if (!_positionCtrl.isClosed) {
      _positionCtrl.add(Duration(milliseconds: targetMs));
    }
  }

  Future<Duration?> getDuration() async {
    final player = _player;
    if (player == null) return _lastDuration;
    try {
      final d = await player.getDuration().timeout(const Duration(milliseconds: 200));
      if (d != null && d > Duration.zero) _lastDuration = d;
      return d ?? _lastDuration;
    } catch (_) {
      return _lastDuration;
    }
  }

  Future<void> _stopUnderlyingPlayer({required bool keepPaused}) async {
    if (!keepPaused) {
      _isPaused = false;
    }
    _deferredStart = null;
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
    _cancelContextTimer();
    final player = _player;
    if (player == null) return;
    try {
      await player.stop().timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }

  Future<void> stop() async {
    _playGen += 1;
    _pauseResumeGen += 1;
    await _stopUnderlyingPlayer(keepPaused: false);
  }

  Future<void> dispose() async {
    _disposed = true;
    _deferredStart = null;
    await stop();
    await _nativeCompleteSub?.cancel();
    _nativeCompleteSub = null;
    await _nativePositionSub?.cancel();
    _nativePositionSub = null;
    if (!_completeCtrl.isClosed) {
      await _completeCtrl.close();
    }
    if (!_positionCtrl.isClosed) {
      await _positionCtrl.close();
    }
    final player = _player;
    _player = null;
    if (player == null) return;
    try {
      await player.dispose().timeout(const Duration(milliseconds: 200));
    } catch (_) {}
  }
}
