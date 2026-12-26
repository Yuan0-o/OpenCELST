import 'dart:async';
import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';

import 'pcm_wav_utils.dart';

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

/// Native audio player wrapper with global speakerphone routing and 2.0x WAV boost.
class BoostedAudioPlayer {
  final AudioPlayer _player = AudioPlayer();
  double _volume = 1.0;

  Stream<void> get onPlayerComplete => _player.onPlayerComplete;

  Future<void> setVolume(double v) async {
    _volume = v.clamp(0.0, 1.0);
    try {
      await _player.setVolume(_volume);
    } catch (_) {}
  }

  Future<Duration?> playBytes(Uint8List bytes, {required String mimeType}) async {
    if (!_globalConfigured) {
      await configureGlobalAudioContext();
    }
    Uint8List playData = bytes;
    if (mimeType == 'audio/wav' && bytes.length > 44) {
      final pcm = stripWavHeader(bytes);
      if (pcm.isNotEmpty) {
        playData = wrapPcm16kMonoAsWav(applyPcmGain(pcm, 2.0));
      }
    }
    await _player.setVolume(_volume.clamp(0.0, 1.0));
    await _player.stop();
    await _player.play(BytesSource(playData, mimeType: mimeType));
    return await _player.getDuration();
  }

  Future<Duration?> getDuration() => _player.getDuration();

  Future<void> stop() async {
    try {
      await _player.stop();
    } catch (_) {}
  }

  Future<void> dispose() async {
    try {
      await _player.dispose();
    } catch (_) {}
  }
}
