import 'dart:io';

import 'package:media_kit/media_kit.dart';

/// Returns the bundled libmpv path when launched inside a Linux AppImage
/// (exported via OPENCELST_LIBMPV by AppRun), or null to use default resolution.
String? resolveBundledLibmpvPath() {
  if (!Platform.isLinux) return null;
  final path = Platform.environment['OPENCELST_LIBMPV']?.trim();
  if (path == null || path.isEmpty) return null;
  return File(path).existsSync() ? path : null;
}

/// Gives native libmpv audio output time to open the OS audio device before
/// advancing playback so opening Part A syllables are never swallowed.
Future<void> configureMpvAudioStartGuard(Player player) async {
  final platform = player.platform;
  if (platform is NativePlayer) {
    try {
      await platform.setProperty('audio-wait-open', '0.5');
    } catch (_) {}
    try {
      await platform.setProperty('audio-stream-silence', 'yes');
    } catch (_) {}
  }
}
