import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;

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
  final AudioPlayer _player = AudioPlayer();
  final StreamController<void> _completeCtrl = StreamController<void>.broadcast();
  StreamSubscription<void>? _nativeCompleteSub;
  final Map<String, Future<File?>> _inFlightDownloads = {};
  Timer? _segmentTimer;
  int _playGen = 0;
  double _volume = 1.0;
  double _playbackRate = 1.0;
  bool _isPaused = false;
  int? _segmentRemainingMs;
  DateTime? _segmentStartAt;

  BoostedAudioPlayer() {
    _nativeCompleteSub = _player.onPlayerComplete.listen((_) {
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

  void _scheduleSegmentTimer(int gen, int remainingMediaMs) {
    _segmentTimer?.cancel();
    _segmentRemainingMs = remainingMediaMs < 0 ? 0 : remainingMediaMs;
    _segmentStartAt = DateTime.now();
    final wallMs = ((_segmentRemainingMs! / _playbackRate).round()).clamp(10, 600000);
    _segmentTimer = Timer(Duration(milliseconds: wallMs), () {
      if (gen != _playGen || _isPaused) return;
      _segmentRemainingMs = null;
      _segmentStartAt = null;
      _player.stop();
      if (!_completeCtrl.isClosed) {
        _completeCtrl.add(null);
      }
    });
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
    try {
      await _player.setVolume(perceptualPlaybackGain(_volume));
    } catch (_) {}
  }

  Future<void> setPlaybackRate(double rate) async {
    final clamped = rate.clamp(0.5, 2.0);
    if ((clamped - _playbackRate).abs() < 0.001) return;
    if (_segmentTimer != null && !_isPaused) {
      _snapshotSegmentRemaining();
    }
    _playbackRate = clamped;
    try {
      await _player.setPlaybackRate(_playbackRate);
    } catch (_) {}
    if (_segmentRemainingMs != null && !_isPaused) {
      _scheduleSegmentTimer(_playGen, _segmentRemainingMs!);
    }
  }

  Future<void> pause() async {
    if (_isPaused) return;
    _isPaused = true;
    if (_segmentTimer != null) {
      _snapshotSegmentRemaining();
      _segmentTimer?.cancel();
      _segmentTimer = null;
    }
    try {
      await _player.pause();
    } catch (_) {}
  }

  Future<void> resume() async {
    if (!_isPaused) return;
    _isPaused = false;
    try {
      await _player.setPlaybackRate(_playbackRate);
      await _player.resume();
    } catch (_) {}
    if (_segmentRemainingMs != null && _segmentRemainingMs! > 0) {
      _scheduleSegmentTimer(_playGen, _segmentRemainingMs!);
    }
  }

  Future<File?> _ensureCachedFile(List<String> urls) async {
    final validUrls = urls.map((e) => e.trim()).where((e) => e.isNotEmpty).toList();
    if (validUrls.isEmpty) return null;
    final key = sha256.convert(utf8.encode(validUrls.first)).toString().substring(0, 16);
    final ext = validUrls.first.toLowerCase().contains('.mp3') ? 'mp3' : 'm4a';
    final target = File('${Directory.systemTemp.path}/opencelst_audio_$key.$ext');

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

  /// Plays an exact `[startSec, endSec]` segment from the first reachable URL in [urls].
  Future<Duration?> playUrlSegment(
    List<String> urls, {
    double startSec = 0,
    double? endSec,
  }) async {
    if (!_globalConfigured) {
      await configureGlobalAudioContext();
    }
    await stop();
    final gen = _playGen;
    final safeStart = startSec < 0 ? 0.0 : startSec;

    final file = await _ensureCachedFile(urls);
    if (gen != _playGen) return null;

    await _player.setVolume(perceptualPlaybackGain(_volume));
    if (file != null) {
      await _player.play(DeviceFileSource(file.path));
    } else {
      final firstUrl = urls.map((e) => e.trim()).firstWhere((e) => e.isNotEmpty, orElse: () => '');
      if (firstUrl.isEmpty) return null;
      await _player.play(UrlSource(firstUrl));
    }

    if (gen != _playGen) return null;
    _isPaused = false;
    try {
      await _player.setPlaybackRate(_playbackRate);
    } catch (_) {}
    if (safeStart > 0) {
      try {
        await _player.seek(Duration(milliseconds: (safeStart * 1000).round()));
      } catch (_) {}
    }

    if (endSec != null && endSec > safeStart) {
      final dur = Duration(milliseconds: ((endSec - safeStart) * 1000).round());
      _scheduleSegmentTimer(gen, dur.inMilliseconds);
      return dur;
    }
    return await _player.getDuration();
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    if (!_globalConfigured) {
      await configureGlobalAudioContext();
    }
    await stop();
    Uint8List playData = bytes;
    if (mimeType == 'audio/wav' && bytes.length > 44) {
      final pcm = stripWavHeader(bytes);
      if (pcm.isNotEmpty) {
        playData = wrapPcm16kMonoAsWav(applyPcmGain(pcm, 2.0));
      }
    }
    _isPaused = false;
    await _player.setVolume(perceptualPlaybackGain(_volume));
    await _player.play(BytesSource(playData, mimeType: mimeType));
    try {
      await _player.setPlaybackRate(_playbackRate);
    } catch (_) {}
    return await _player.getDuration();
  }

  Future<Duration?> getDuration() => _player.getDuration();

  Future<void> stop() async {
    _playGen += 1;
    _isPaused = false;
    _segmentRemainingMs = null;
    _segmentStartAt = null;
    _segmentTimer?.cancel();
    _segmentTimer = null;
    try {
      await _player.stop();
    } catch (_) {}
  }

  Future<void> dispose() async {
    await stop();
    await _nativeCompleteSub?.cancel();
    await _completeCtrl.close();
    try {
      await _player.dispose();
    } catch (_) {}
  }
}
