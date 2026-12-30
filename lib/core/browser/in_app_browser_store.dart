import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../ui/widgets/in_app_web_view.dart';
import 'in_app_browser_download.dart';
import 'in_app_browser_downloader.dart';

class BrowserHistoryEntry {
  final String url;
  final String title;
  final DateTime visitedAt;

  const BrowserHistoryEntry({
    required this.url,
    required this.title,
    required this.visitedAt,
  });

  Map<String, dynamic> toJson() => {
        'url': url,
        'title': title,
        'visitedAt': visitedAt.toIso8601String(),
      };

  static BrowserHistoryEntry? fromJson(Map<String, dynamic> json) {
    final url = (json['url'] ?? '').toString().trim();
    if (url.isEmpty) return null;
    return BrowserHistoryEntry(
      url: url,
      title: (json['title'] ?? url).toString(),
      visitedAt: DateTime.tryParse((json['visitedAt'] ?? '').toString()) ??
          DateTime.now(),
    );
  }
}

/// Persistent singleton store for in-app browser history, downloads (with
/// pause/resume/cancel/delete-file), and retention preferences.
class InAppBrowserStore extends ChangeNotifier {
  InAppBrowserStore._();
  static final InAppBrowserStore instance = InAppBrowserStore._();

  static const String _historyKey = 'opencelst_browser_history_v1';
  static const String _downloadsKey = 'opencelst_browser_downloads_v1';
  static const String _retentionKey = 'opencelst_browser_retention_v1';
  static const String _searchEngineKey = 'opencelst_browser_search_engine_v1';
  static const int _maxHistory = 300;
  static const int _maxDownloads = 100;

  final List<BrowserHistoryEntry> _history = [];
  final List<BrowserDownloadItem> _downloads = [];
  final Map<String, BrowserDownloadCancellationToken> _tokens = {};
  final Map<String, BrowserDownloadRequest> _requests = {};
  String _retentionPolicy = 'all'; // default: save all
  BrowserSearchEngine _searchEngine = BrowserSearchEngine.bing;
  bool _loaded = false;
  int _seq = 0;

  List<BrowserHistoryEntry> get history => List.unmodifiable(_history);
  List<BrowserDownloadItem> get downloads => List.unmodifiable(_downloads);
  String get retentionPolicy => _retentionPolicy;
  BrowserSearchEngine get searchEngine => _searchEngine;

  @visibleForTesting
  void resetForTesting() {
    for (final token in _tokens.values) {
      token.cancel();
    }
    _tokens.clear();
    _requests.clear();
    _history.clear();
    _downloads.clear();
    _retentionPolicy = 'all';
    _searchEngine = BrowserSearchEngine.bing;
    _loaded = false;
    _seq = 0;
  }

  Future<void> ensureLoaded() async {
    if (_loaded) return;
    _loaded = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      final ret = prefs.getString(_retentionKey);
      if (ret != null && ret.isNotEmpty) {
        _retentionPolicy = ret;
      }
      _searchEngine = browserSearchEngineFromId(
        prefs.getString(_searchEngineKey),
      );
      final rawHist = prefs.getString(_historyKey);
      if (rawHist != null && rawHist.isNotEmpty) {
        final decoded = jsonDecode(rawHist);
        if (decoded is List) {
          _history.clear();
          for (final e in decoded) {
            if (e is Map) {
              final item = BrowserHistoryEntry.fromJson(Map<String, dynamic>.from(e));
              if (item != null) _history.add(item);
            }
          }
        }
      }
      final rawDl = prefs.getString(_downloadsKey);
      if (rawDl != null && rawDl.isNotEmpty) {
        final decoded = jsonDecode(rawDl);
        if (decoded is List) {
          _downloads.clear();
          for (final e in decoded) {
            if (e is Map) {
              _downloads.add(BrowserDownloadItem.fromJson(Map<String, dynamic>.from(e)));
            }
          }
        }
      }
    } catch (_) {}
    notifyListeners();
  }

  Future<void> _persist() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_retentionKey, _retentionPolicy);
      await prefs.setString(_searchEngineKey, _searchEngine.id);
      await prefs.setString(
        _historyKey,
        jsonEncode(_history.take(_maxHistory).map((e) => e.toJson()).toList()),
      );
      await prefs.setString(
        _downloadsKey,
        jsonEncode(_downloads.take(_maxDownloads).map((e) => e.toJson()).toList()),
      );
    } catch (_) {}
  }

  Future<void> setRetentionPolicy(String policy) async {
    _retentionPolicy = policy;
    notifyListeners();
    await _persist();
  }

  Future<void> setSearchEngine(BrowserSearchEngine engine) async {
    if (_searchEngine == engine) return;
    _searchEngine = engine;
    notifyListeners();
    await _persist();
  }

  void recordVisit(String url, String title) {
    final cleanUrl = url.trim();
    if (!cleanUrl.startsWith('http')) return;
    if (_history.isNotEmpty && _history.first.url == cleanUrl) {
      if (title.trim().isNotEmpty && title.trim() != _history.first.title) {
        _history[0] = BrowserHistoryEntry(
          url: cleanUrl,
          title: title.trim(),
          visitedAt: DateTime.now(),
        );
        unawaited(_persist());
      }
      return;
    }
    _history.insert(
      0,
      BrowserHistoryEntry(
        url: cleanUrl,
        title: title.trim().isNotEmpty ? title.trim() : cleanUrl,
        visitedAt: DateTime.now(),
      ),
    );
    if (_history.length > _maxHistory) {
      _history.removeRange(_maxHistory, _history.length);
    }
    unawaited(_persist());
    notifyListeners();
  }

  Future<void> clearDataSince(Duration? window) async {
    await ensureLoaded();
    if (window == null) {
      _history.clear();
      _downloads.removeWhere((d) => !d.isActive);
    } else {
      final cutoff = DateTime.now().subtract(window);
      _history.removeWhere((h) => h.visitedAt.isAfter(cutoff));
      _downloads.removeWhere((d) => !d.isActive && d.startedAt.isAfter(cutoff));
    }
    await clearWebViewBrowsingData();
    await _persist();
    notifyListeners();
  }

  BrowserDownloadItem enqueueDownload(
    BrowserDownloadRequest request, {
    String? resumeId,
    String? resumePath,
  }) {
    final id = resumeId ?? 'dl_${DateTime.now().millisecondsSinceEpoch}_${++_seq}';
    final initialName = resolveDownloadFilename(
      url: request.url,
      suggestedFilename: request.suggestedFilename,
      contentType: request.mimeType,
    );
    final existingIdx = _downloads.indexWhere((d) => d.id == id);
    final item = existingIdx >= 0
        ? _downloads[existingIdx].copyWith(
            status: BrowserDownloadStatus.downloading,
            message: '正在恢复下载...',
          )
        : BrowserDownloadItem(
            id: id,
            url: request.url,
            filename: initialName,
            status: BrowserDownloadStatus.downloading,
            startedAt: DateTime.now(),
            message: '正在下载...',
          );
    if (existingIdx >= 0) {
      _downloads[existingIdx] = item;
    } else {
      _downloads.insert(0, item);
    }
    final token = BrowserDownloadCancellationToken();
    _tokens[id] = token;
    _requests[id] = request;
    notifyListeners();
    unawaited(_persist());

    unawaited(() async {
      final result = await executeBrowserDownload(
        request: request,
        cancelToken: token,
        resumePath: resumePath,
        onProgress: (received, total, filename) {
          final idx = _downloads.indexWhere((d) => d.id == id);
          if (idx < 0) return;
          _downloads[idx] = _downloads[idx].copyWith(
            filename: filename,
            receivedBytes: received,
            totalBytes: total,
            status: BrowserDownloadStatus.downloading,
          );
          notifyListeners();
        },
      );
      _tokens.remove(id);
      final idx = _downloads.indexWhere((d) => d.id == id);
      if (idx >= 0) {
        _downloads[idx] = _downloads[idx].copyWith(
          filename: result.filename,
          status: result.status,
          receivedBytes: result.receivedBytes,
          totalBytes: result.totalBytes,
          savedPath: result.savedPath,
          message: result.message,
        );
        unawaited(_persist());
        notifyListeners();
      }
    }());
    return item;
  }

  void pauseDownload(String id) {
    final token = _tokens[id];
    if (token != null) {
      token.pause();
    }
    final idx = _downloads.indexWhere((d) => d.id == id);
    if (idx >= 0 && _downloads[idx].isActive) {
      _downloads[idx] = _downloads[idx].copyWith(
        status: BrowserDownloadStatus.paused,
        message: '已暂停下载',
      );
      unawaited(_persist());
      notifyListeners();
    }
  }

  void resumeDownload(String id) {
    final idx = _downloads.indexWhere((d) => d.id == id);
    if (idx < 0) return;
    final item = _downloads[idx];
    final req = _requests[id] ?? BrowserDownloadRequest(url: item.url, suggestedFilename: item.filename);
    enqueueDownload(req, resumeId: id, resumePath: item.savedPath);
  }

  void cancelDownload(String id) {
    final token = _tokens.remove(id);
    token?.cancel();
    final idx = _downloads.indexWhere((d) => d.id == id);
    if (idx >= 0) {
      final path = _downloads[idx].savedPath;
      if (path != null && path.isNotEmpty) {
        unawaited(deleteDownloadedFile('$path.part'));
      }
      _downloads[idx] = _downloads[idx].copyWith(
        status: BrowserDownloadStatus.cancelled,
        message: '已取消下载',
      );
      unawaited(_persist());
      notifyListeners();
    }
  }

  Future<bool> deleteDownloadFileAndRecord(String id) async {
    final idx = _downloads.indexWhere((d) => d.id == id);
    if (idx < 0) return false;
    final item = _downloads[idx];
    _tokens.remove(id)?.cancel();
    final deleted = await deleteDownloadedFile(item.savedPath);
    _downloads.removeAt(idx);
    await _persist();
    notifyListeners();
    return deleted;
  }

  void clearFinishedDownloads() {
    _downloads.removeWhere((d) => !d.isActive && !d.isPaused);
    unawaited(_persist());
    notifyListeners();
  }
}
