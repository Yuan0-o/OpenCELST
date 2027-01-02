import 'dart:io';

import 'package:flutter/foundation.dart';

/// Resolves portable USB-drive data storage when running a portable build
/// (`OPENCELST_PORTABLE=1`, `.portable` marker file, or `OpenCELST_Data` folder
/// next to the executable). All user data lives under `<exe_dir>/OpenCELST_Data/`
/// so nothing is written to the host machine's profile directory or registry.
class PortablePaths {
  const PortablePaths._();

  static bool? _cachedPortable;
  static bool? _overrideIsPortable;
  static Directory? _overrideDataDir;

  @visibleForTesting
  static void overrideForTest({
    required bool isPortable,
    Directory? dataDir,
  }) {
    _overrideIsPortable = isPortable;
    _overrideDataDir = dataDir;
    _cachedPortable = null;
  }

  @visibleForTesting
  static void resetForTest() {
    _overrideIsPortable = null;
    _overrideDataDir = null;
    _cachedPortable = null;
  }

  static bool get isPortable {
    if (_overrideIsPortable != null) return _overrideIsPortable!;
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
    if (_overrideDataDir != null) {
      if (!_overrideDataDir!.existsSync()) {
        _overrideDataDir!.createSync(recursive: true);
      }
      return _overrideDataDir;
    }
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

  /// Ensures and returns `<dataDir>/<relativePath>` in portable mode, or `null` otherwise.
  static Directory? resolveSubdir(String relativePath) {
    final root = ensurePortableDataDir();
    if (root == null) return null;
    final clean = relativePath
        .replaceAll('\\', Platform.pathSeparator)
        .replaceAll('/', Platform.pathSeparator)
        .replaceFirst(RegExp(r'^[/\\]+'), '');
    final dir = Directory('${root.path}${Platform.pathSeparator}$clean');
    if (!dir.existsSync()) {
      dir.createSync(recursive: true);
    }
    return dir;
  }

  /// Returns `<dataDir>/cache/<folderName>` in portable mode, or `<systemTemp>/<folderName>` otherwise.
  static Directory resolveTempDir(String folderName) {
    final portable = resolveSubdir('cache${Platform.pathSeparator}$folderName');
    if (portable != null) return portable;
    final dir = Directory(
      '${Directory.systemTemp.path}${Platform.pathSeparator}$folderName',
    );
    if (!dir.existsSync()) {
      dir.createSync(recursive: true);
    }
    return dir;
  }

  /// Returns `<dataDir>/Downloads` in portable mode, or `null` otherwise.
  static Directory? resolveDownloadsDir() => resolveSubdir('Downloads');
}
