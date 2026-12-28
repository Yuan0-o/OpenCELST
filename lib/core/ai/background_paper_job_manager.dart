import 'dart:async';

import 'package:flutter/foundation.dart';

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
  });

  bool get isActive => status == BackgroundJobStatus.running;
  bool get isReady => status == BackgroundJobStatus.succeeded;
  bool get isFailed => status == BackgroundJobStatus.failed;
}

/// Tracks cloud AI paper generation jobs in the background across modals, tabs,
/// and app restarts. Fires local system notifications on completion / failure.
class BackgroundPaperJobManager extends ChangeNotifier {
  final AiPaperService service;
  final List<BackgroundPaperJob> _jobs = [];
  final Set<String> _notifiedTerminalIds = {};
  final Map<String, CelstPaper> _downloadedPapers = {};
  final Set<String> _dismissedIds = {};
  bool _initialSyncDone = false;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  BackgroundPaperJobManager({required this.service});

  List<BackgroundPaperJob> get visibleJobs => _jobs
      .where((j) => !_dismissedIds.contains(j.jobId))
      .toList(growable: false);

  bool get hasActiveJob => _jobs.any((j) => j.isActive);

  void startWatching() {
    unawaited(requestLocalNotificationPermission());
    unawaited(syncNow());
    _ensureTimer();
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
        final stRaw = (raw['status'] ?? '').toString().trim().toLowerCase();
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
        if (status == BackgroundJobStatus.succeeded && paper == null) {
          paper = await service.downloadFinishedJobPaper(jid);
          if (paper != null) {
            _downloadedPapers[jid] = paper;
          }
        }

        final canMarkNotified = status == BackgroundJobStatus.failed ||
            (status == BackgroundJobStatus.succeeded && paper != null);
        if (canMarkNotified && !_notifiedTerminalIds.contains(jid)) {
          _notifiedTerminalIds.add(jid);
          // On cold start, seed existing terminal job IDs silently without firing
          // stale notifications from previous sessions.
          if (_initialSyncDone) {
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
                      : '云端试卷已生成完成，回到应用即可进入考试。',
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
          ),
        );
      }

      _jobs
        ..clear()
        ..addAll(next.take(6));
      _initialSyncDone = true;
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
    await service.cancelJobById(jobId);
    _dismissedIds.add(jobId);
    _jobs.removeWhere((j) => j.jobId == jobId);
    notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _pollTimer?.cancel();
    super.dispose();
  }
}
