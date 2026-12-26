import 'dart:io';

/// Returns the bundled libmpv path when launched inside a Linux AppImage
/// (exported via OPENCELST_LIBMPV by AppRun), or null to use default resolution.
String? resolveBundledLibmpvPath() {
  if (!Platform.isLinux) return null;
  final path = Platform.environment['OPENCELST_LIBMPV']?.trim();
  if (path == null || path.isEmpty) return null;
  return File(path).existsSync() ? path : null;
}
