import 'dart:io';

/// Resolves portable USB-drive data storage when running a portable build
/// (`OPENCELST_PORTABLE=1` or `.portable` marker file next to the executable).
/// All user data lives under `<exe_dir>/OpenCELST_Data/` so nothing is written
/// to the host machine's profile directory.
class PortablePaths {
  const PortablePaths._();

  static bool? _cachedPortable;

  static bool get isPortable {
    if (_cachedPortable != null) return _cachedPortable!;
    if (const bool.fromEnvironment('OPENCELST_PORTABLE', defaultValue: false)) {
      _cachedPortable = true;
      return true;
    }
    try {
      final env = Platform.environment['OPENCELST_PORTABLE']?.trim();
      if (env == '1' || env?.toLowerCase() == 'true') {
        _cachedPortable = true;
        return true;
      }
      if (Platform.isWindows || Platform.isLinux) {
        final exeDir = File(Platform.resolvedExecutable).parent.path;
        final marker = File('$exeDir${Platform.pathSeparator}.portable');
        final dataDir = Directory('$exeDir${Platform.pathSeparator}OpenCELST_Data');
        if (marker.existsSync() || dataDir.existsSync()) {
          _cachedPortable = true;
          return true;
        }
      }
    } catch (_) {}
    _cachedPortable = false;
    return false;
  }

  static Directory? ensurePortableDataDir() {
    if (!isPortable) return null;
    try {
      final base = Platform.environment['OPENCELST_DATA_DIR']?.trim();
      final exeDir = File(Platform.resolvedExecutable).parent.path;
      final dir = Directory(
        (base != null && base.isNotEmpty)
            ? base
            : '$exeDir${Platform.pathSeparator}OpenCELST_Data',
      );
      if (!dir.existsSync()) {
        dir.createSync(recursive: true);
      }
      return dir;
    } catch (_) {
      return null;
    }
  }
}
