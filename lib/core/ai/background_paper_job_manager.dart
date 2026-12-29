import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../models/celst_paper.dart';
import '../notifications/local_notification_service.dart';
import 'ai_paper_service.dart';

enum BackgroundJobStatus { running, succeeded, failed, cancelled }

class BackgroundPaperJob {
  final String jobId;
  final String paperId;
  final String section; // full | part_a | part_b | part_c
  final String difficulty;
  final BackgroundJobStatus status;
  final int progress;
  final String message;
  final String? error;
  final CelstPaper? readyPaper;
  final bool isQueued;
  final int aheadCount;
  final int queuePosition;
  final int queueTotal;

  const BackgroundPaperJob({
    required this.jobId,
    required this.paperId,
    required this.section,
    required this.difficulty,
    required this.status,
    required this.progress,
    required this.message,
    this.error,
    this.readyPaper,
    this.isQueued = false,
    this.aheadCount = 0,
    this.queuePosition = 0,
    this.queueTotal = 0,
  });

  bool get isActive => status == BackgroundJobStatus.running;
  bool get isReady => status == BackgroundJobStatus.succeeded;
  bool get isFailed => status == BackgroundJobStatus.failed;

  Map<String, dynamic> toCacheJson() => {
        'job_id': jobId,
        'paper_id': paperId,
        'section': section,
        'difficulty': difficulty,
        'status': status.name,
        'progress': progress,
        'message': message,
        'queued': isQueued,
        'ahead_count': aheadCount,
        'queue_position': queuePosition,
        'queue_total': queueTotal,
      };

  static BackgroundPaperJob? fromCacheJson(Map<String, dynamic> json) {
    final jid = (json['job_id'] ?? '').toString().trim();
    if (jid.isEmpty) return null;
    final st = (json['status'] ?? '').toString().trim().toLowerCase();
    if (st != 'running' && st != 'queued') return null;
    return BackgroundPaperJob(
      jobId: jid,
      paperId: (json['paper_id'] ?? '').toString().trim(),
      section: (json['section'] ?? 'full').toString().trim(),
      difficulty: (json['difficulty'] ?? 'standard').toString().trim(),
      status: BackgroundJobStatus.running,
      progress: ((json['progress'] as num?)?.toInt() ?? 0).clamp(0, 100),
      message: (json['message'] ?? '正在后台生成...').toString().trim(),
      isQueued: json['queued'] == true || st == 'queued',
      aheadCount: ((json['ahead_count'] as num?)?.toInt() ?? 0).clamp(0, 9999),
      queuePosition:
          ((json['queue_position'] as num?)?.toInt() ?? 0).clamp(0, 9999),
      queueTotal: ((json['queue_total'] as num?)?.toInt() ?? 0).clamp(0, 9999),
    );
  }
}

/// Tracks cloud AI paper generation jobs in the background across modals, tabs,
/// devices, and app restarts.
///
/// - Persists active job snapshot so reopening the app keeps the progress bar
///   pinned immediately without re-popping/jumping.
/// - Persists notified job IDs so completed jobs never fire duplicate alerts.
/// - Automatically ingests finished papers via [onPaperReady] without keeping
///   a sticky "已生成" banner on the Home screen.
class BackgroundPaperJobManager extends ChangeNotifier {
  static const String _activeCacheKey = 'opencelst_active_paper_job_v1';
  static const String _notifiedIdsKey = 'opencelst_notified_paper_jobs_v1';

  final AiPaperService service;
  void Function(CelstPaper paper, String section, String jobId)? onPaperReady;
  VoidCallback? onJobSettled;

  final List<BackgroundPaperJob> _jobs = [];
  final Set<String> _notifiedTerminalIds = {};
  final Map<String, CelstPaper> _downloadedPapers = {};
  final Set<String> _dismissedIds = {};
  final Set<String> _ingestedPaperJobIds = {};
  bool _initialSyncDone = false;
  bool _cacheLoaded = false;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  BackgroundPaperJobManager({
    required this.service,
    this.onPaperReady,
    this.onJobSettled,
  });

  /// Only active (running/queued) jobs are surfaced as a pinned Home banner.
  List<BackgroundPaperJob> get activeJobs => _jobs
      .where((j) => j.isActive && !_dismissedIds.contains(j.jobId))
      .toList(growable: false);

  /// Kept for compatibility: surfaces active jobs only (completed prompts removed).
  List<BackgroundPaperJob> get visibleJobs => activeJobs;

  bool get hasActiveJob => _jobs.any((j) => j.isActive);

  CelstPaper? getDownloadedPaper({String? jobId, String? paperId}) {
    if (jobId != null && jobId.isNotEmpty) {
      final p = _downloadedPapers[jobId];
      if (p != null) return p;
    }
    if (paperId != null && paperId.isNotEmpty) {
      for (final p in _downloadedPapers.values) {
        if (p.id == paperId) return p;
      }
    }
    return null;
  }

  Future<void> loadCachedSnapshot() async {
    if (_cacheLoaded) return;
    _cacheLoaded = true;
    try {
      final prefs = await SharedPreferences.getInstance();
      final notified = prefs.getStringList(_notifiedIdsKey);
      if (notified != null) {
        _notifiedTerminalIds.addAll(notified);
      }
      final rawActive = prefs.getString(_activeCacheKey);
      if (rawActive != null && rawActive.isNotEmpty) {
        final decoded = jsonDecode(rawActive);
        if (decoded is Map<String, dynamic>) {
          final cached = BackgroundPaperJob.fromCacheJson(decoded);
          if (cached != null && _jobs.isEmpty) {
            _jobs.add(cached);
            notifyListeners();
          }
        }
      }
    } catch (_) {}
  }

  Future<void> _persistActiveAndNotified() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final active = _jobs.where((j) => j.isActive).toList(growable: false);
      if (active.isNotEmpty) {
        await prefs.setString(_activeCacheKey, jsonEncode(active.first.toCacheJson()));
      } else {
        await prefs.remove(_activeCacheKey);
      }
      final trimmedNotified = _notifiedTerminalIds.toList(growable: false);
      final keep = trimmedNotified.length > 60
          ? trimmedNotified.sublist(trimmedNotified.length - 60)
          : trimmedNotified;
      await prefs.setStringList(_notifiedIdsKey, keep);
    } catch (_) {}
  }

  void startWatching() {
    unawaited(requestLocalNotificationPermission());
    unawaited(loadCachedSnapshot().then((_) => syncNow()));
    _ensureTimer();
  }

  void stopAndClear() {
    _pollTimer?.cancel();
    _pollTimer = null;
    _jobs.clear();
    _downloadedPapers.clear();
    _dismissedIds.clear();
    _ingestedPaperJobIds.clear();
    _initialSyncDone = false;
    unawaited(_persistActiveAndNotified());
    notifyListeners();
  }

  void _ensureTimer() {
    _pollTimer?.cancel();
    _pollTimer = Timer.periodic(const Duration(seconds: 4), (_) {
      if (_disposed) return;
      unawaited(syncNow());
    });
  }

  Future<void> syncNow() async {
    if (_disposed || _polling) return;
    if (!service.config.hasBackendServer) return;
    _polling = true;
    try {
      final rawList = await service.listUserJobs();
      if (_disposed) return;
      final next = <BackgroundPaperJob>[];
      for (final raw in rawList) {
        final jid = (raw['job_id'] ?? '').toString().trim();
        if (jid.isEmpty) continue;
        final pid = (raw['paper_id'] ?? '').toString().trim();
        final sec = (raw['section'] ?? 'full').toString().trim();
        final diff = (raw['difficulty'] ?? 'standard').toString().trim();
        final dlUrl = raw['download_url']?.toString().trim();
        final stRaw = (raw['status'] ?? '').toString().trim().toLowerCase();
        final isQueued = stRaw == 'queued' || raw['queued'] == true;
        final aheadCount =
            ((raw['ahead_count'] as num?)?.toInt() ?? 0).clamp(0, 9999);
        final queuePosition =
            ((raw['queue_position'] as num?)?.toInt() ?? 0).clamp(0, 9999);
        final queueTotal =
            ((raw['queue_total'] as num?)?.toInt() ?? 0).clamp(0, 9999);
        final status = switch (stRaw) {
          'succeeded' => BackgroundJobStatus.succeeded,
          'failed' => BackgroundJobStatus.failed,
          'cancelled' => BackgroundJobStatus.cancelled,
          _ => BackgroundJobStatus.running,
        };
        if (status == BackgroundJobStatus.cancelled) continue;
        final pct = ((raw['progress'] as num?)?.toInt() ?? 0).clamp(0, 100);
        final msg = (raw['message'] ?? '').toString().trim();
        final err = raw['error']?.toString().trim();

        CelstPaper? paper = _downloadedPapers[jid];
        if (status == BackgroundJobStatus.succeeded &&
            paper == null &&
            !_notifiedTerminalIds.contains(jid)) {
          paper = await service.downloadFinishedJobPaper(
            jid,
            downloadUrl: dlUrl,
            paperId: pid,
          );
          if (paper != null) {
            _downloadedPapers[jid] = paper;
          }
        }

        if (status == BackgroundJobStatus.succeeded &&
            paper != null &&
            !_ingestedPaperJobIds.contains(jid)) {
          _ingestedPaperJobIds.add(jid);
          onPaperReady?.call(paper, sec, jid);
        }

        final canMarkNotified = status == BackgroundJobStatus.failed ||
            (status == BackgroundJobStatus.succeeded && paper != null);
        if (canMarkNotified && !_notifiedTerminalIds.contains(jid)) {
          _notifiedTerminalIds.add(jid);
          onJobSettled?.call();
          if (_initialSyncDone) {
            final payload = jsonEncode({
              'type': 'paper_ready',
              'jobId': jid,
              'paperId': paper?.id ?? pid,
              'section': sec,
            });
            if (status == BackgroundJobStatus.succeeded) {
              final label = switch (sec) {
                'part_a' => 'Part A 专项题',
                'part_b' => 'Part B 专项题',
                'part_c' => 'Part C 专项题',
                _ => 'AI 模拟全卷',
              };
              unawaited(
                showLocalSystemNotification(
                  title: 'OpenCELST · $label已生成',
                  body: paper?.title.isNotEmpty == true
                      ? '「${paper!.title}」已就绪，点击进入考试。'
                      : '云端试卷已生成完成，点击进入考试。',
                  payload: payload,
                ),
              );
            } else {
              unawaited(
                showLocalSystemNotification(
                  title: 'OpenCELST · AI 生成失败',
                  body: (err != null && err.isNotEmpty)
                      ? err
                      : '云端生成任务未完成，请稍后重试。',
                ),
              );
            }
          }
        }

        next.add(
          BackgroundPaperJob(
            jobId: jid,
            paperId: pid,
            section: sec,
            difficulty: diff,
            status: status,
            progress: pct,
            message: msg,
            error: err,
            readyPaper: paper,
            isQueued: isQueued,
            aheadCount: aheadCount,
            queuePosition: queuePosition,
            queueTotal: queueTotal,
          ),
        );
      }

      _jobs
        ..clear()
        ..addAll(next.take(6));
      _initialSyncDone = true;
      unawaited(_persistActiveAndNotified());
      notifyListeners();
    } catch (_) {
    } finally {
      _polling = false;
    }
  }

  void markBackgroundContinued() {
    unawaited(requestLocalNotificationPermission());
    _ensureTimer();
    unawaited(syncNow());
  }

  void dismissJob(String jobId) {
    _dismissedIds.add(jobId);
    notifyListeners();
  }

  Future<void> cancelJob(String jobId) async {
    _dismissedIds.add(jobId);
    _jobs.removeWhere((j) => j.jobId == jobId);
    unawaited(_persistActiveAndNotified());
    notifyListeners();
    await service.cancelJobById(jobId);
    onJobSettled?.call();
    unawaited(syncNow());
  }

  @override
  void dispose() {
    _disposed = true;
    _pollTimer?.cancel();
    super.dispose();
  }
}
