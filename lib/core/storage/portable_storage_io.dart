import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:shared_preferences_platform_interface/shared_preferences_async_platform_interface.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';
import 'package:shared_preferences_platform_interface/types.dart';

import 'portable_paths.dart';

/// Serialized atomic JSON file backing for both legacy and async
/// `shared_preferences` stores in portable USB mode.
class _PortableJsonBacking {
  final File file;
  final File _tmpFile;
  final File _bakFile;
  Map<String, Object>? _cache;
  Future<void> _writeQueue = Future<void>.value();

  _PortableJsonBacking(this.file)
      : _tmpFile = File('${file.path}.tmp'),
        _bakFile = File('${file.path}.bak');

  Map<String, Object> _normalizeMap(Map<dynamic, dynamic> raw) {
    final out = <String, Object>{};
    raw.forEach((k, v) {
      if (k is! String || v == null) return;
      if (v is List) {
        out[k] = v.map((e) => e.toString()).toList(growable: false);
      } else if (v is bool || v is int || v is double || v is String) {
        out[k] = v;
      }
    });
    return out;
  }

  Map<String, Object>? _tryLoadFile(File target) {
    try {
      if (!target.existsSync()) return null;
      final content = target.readAsStringSync();
      if (content.trim().isEmpty) return <String, Object>{};
      final decoded = jsonDecode(content);
      if (decoded is Map) {
        return _normalizeMap(decoded);
      }
    } catch (_) {}
    return null;
  }

  Map<String, Object> readAll() {
    if (_cache != null) return _cache!;
    final primary = _tryLoadFile(file);
    if (primary != null) {
      _cache = primary;
      return _cache!;
    }
    final backup = _tryLoadFile(_bakFile);
    if (backup != null) {
      _cache = backup;
      return _cache!;
    }
    _cache = <String, Object>{};
    return _cache!;
  }

  Future<bool> persist() {
    final completer = Completer<bool>();
    final snapshot = jsonEncode(_cache ?? const <String, Object>{});
    _writeQueue = _writeQueue.then((_) async {
      try {
        if (!file.parent.existsSync()) {
          file.parent.createSync(recursive: true);
        }
        _tmpFile.writeAsStringSync(snapshot, flush: true);
        if (file.existsSync()) {
          try {
            file.copySync(_bakFile.path);
          } catch (_) {}
        }
        try {
          _tmpFile.renameSync(file.path);
        } on FileSystemException {
          // Windows rename cannot overwrite an existing file on some FS drivers.
          _tmpFile.copySync(file.path);
          try {
            _tmpFile.deleteSync();
          } catch (_) {}
        }
        completer.complete(true);
      } catch (_) {
        completer.complete(false);
      }
    });
    return completer.future;
  }

  Future<bool> setValue(String key, Object value) {
    final data = readAll();
    if (value is List<String>) {
      data[key] = List<String>.from(value);
    } else {
      data[key] = value;
    }
    return persist();
  }

  Future<bool> remove(String key) {
    final data = readAll();
    data.remove(key);
    return persist();
  }

  Future<bool> clearMatching({String prefix = '', Set<String>? allowList}) {
    final data = readAll();
    data.removeWhere((k, _) {
      if (prefix.isNotEmpty && !k.startsWith(prefix)) return false;
      if (allowList != null && !allowList.contains(k)) return false;
      return true;
    });
    return persist();
  }

  Map<String, Object> getMatching({String prefix = '', Set<String>? allowList}) {
    final data = readAll();
    final out = <String, Object>{};
    data.forEach((k, v) {
      if (prefix.isNotEmpty && !k.startsWith(prefix)) return;
      if (allowList != null && !allowList.contains(k)) return;
      out[k] = v is List<String> ? List<String>.from(v) : v;
    });
    return out;
  }
}

/// Redirects all `SharedPreferences.getInstance()` calls into
/// `<OpenCELST_Data>/shared_preferences.json` instead of Windows registry /
/// host OS profile directories.
class PortableSharedPreferencesStore extends SharedPreferencesStorePlatform {
  static const String _defaultPrefix = 'flutter.';

  final _PortableJsonBacking _backing;

  PortableSharedPreferencesStore(File file) : _backing = _PortableJsonBacking(file);

  PortableSharedPreferencesStore._withBacking(this._backing);

  File get storageFile => _backing.file;

  @override
  Future<bool> clear() => clearWithParameters(
        ClearParameters(filter: PreferencesFilter(prefix: _defaultPrefix)),
      );

  @override
  Future<bool> clearWithPrefix(String prefix) => clearWithParameters(
        ClearParameters(filter: PreferencesFilter(prefix: prefix)),
      );

  @override
  Future<bool> clearWithParameters(ClearParameters parameters) =>
      _backing.clearMatching(
        prefix: parameters.filter.prefix,
        allowList: parameters.filter.allowList,
      );

  @override
  Future<Map<String, Object>> getAll() => getAllWithParameters(
        GetAllParameters(filter: PreferencesFilter(prefix: _defaultPrefix)),
      );

  @override
  Future<Map<String, Object>> getAllWithPrefix(String prefix) =>
      getAllWithParameters(
        GetAllParameters(filter: PreferencesFilter(prefix: prefix)),
      );

  @override
  Future<Map<String, Object>> getAllWithParameters(
    GetAllParameters parameters,
  ) async =>
      _backing.getMatching(
        prefix: parameters.filter.prefix,
        allowList: parameters.filter.allowList,
      );

  @override
  Future<bool> remove(String key) => _backing.remove(key);

  @override
  Future<bool> setValue(String valueType, String key, Object value) =>
      _backing.setValue(key, value);
}

/// Redirects `SharedPreferencesAsync` calls to the same portable JSON file.
base class PortableSharedPreferencesAsyncStore
    extends SharedPreferencesAsyncPlatform {
  final _PortableJsonBacking _backing;

  PortableSharedPreferencesAsyncStore._withBacking(this._backing);

  @override
  Future<void> clear(
    ClearPreferencesParameters parameters,
    SharedPreferencesOptions options,
  ) async {
    await _backing.clearMatching(allowList: parameters.filter.allowList);
  }

  @override
  Future<bool?> getBool(String key, SharedPreferencesOptions options) async {
    final v = _backing.readAll()[key];
    return v is bool ? v : null;
  }

  @override
  Future<double?> getDouble(String key, SharedPreferencesOptions options) async {
    final v = _backing.readAll()[key];
    return v is double ? v : null;
  }

  @override
  Future<int?> getInt(String key, SharedPreferencesOptions options) async {
    final v = _backing.readAll()[key];
    return v is int ? v : null;
  }

  @override
  Future<Set<String>> getKeys(
    GetPreferencesParameters parameters,
    SharedPreferencesOptions options,
  ) async =>
      (await getPreferences(parameters, options)).keys.toSet();

  @override
  Future<Map<String, Object>> getPreferences(
    GetPreferencesParameters parameters,
    SharedPreferencesOptions options,
  ) async =>
      _backing.getMatching(allowList: parameters.filter.allowList);

  @override
  Future<String?> getString(String key, SharedPreferencesOptions options) async {
    final v = _backing.readAll()[key];
    return v is String ? v : null;
  }

  @override
  Future<List<String>?> getStringList(
    String key,
    SharedPreferencesOptions options,
  ) async {
    final v = _backing.readAll()[key];
    return v is List<String> ? List<String>.from(v) : null;
  }

  @override
  Future<void> setBool(
    String key,
    bool value,
    SharedPreferencesOptions options,
  ) async {
    await _backing.setValue(key, value);
  }

  @override
  Future<void> setDouble(
    String key,
    double value,
    SharedPreferencesOptions options,
  ) async {
    await _backing.setValue(key, value);
  }

  @override
  Future<void> setInt(
    String key,
    int value,
    SharedPreferencesOptions options,
  ) async {
    await _backing.setValue(key, value);
  }

  @override
  Future<void> setString(
    String key,
    String value,
    SharedPreferencesOptions options,
  ) async {
    await _backing.setValue(key, value);
  }

  @override
  Future<void> setStringList(
    String key,
    List<String> value,
    SharedPreferencesOptions options,
  ) async {
    await _backing.setValue(key, value);
  }
}

/// Initializes portable USB storage overrides before any `SharedPreferences`
/// access occurs. Returns `true` when portable redirection is active.
bool initializePortableStorage({Directory? overrideDataDir}) {
  final dir = overrideDataDir ?? PortablePaths.ensurePortableDataDir();
  if (dir == null) return false;
  if (!dir.existsSync()) {
    dir.createSync(recursive: true);
  }
  final prefsFile = File(
    '${dir.path}${Platform.pathSeparator}shared_preferences.json',
  );
  final backing = _PortableJsonBacking(prefsFile);
  SharedPreferencesStorePlatform.instance =
      PortableSharedPreferencesStore._withBacking(backing);
  SharedPreferencesAsyncPlatform.instance =
      PortableSharedPreferencesAsyncStore._withBacking(backing);
  return true;
}
