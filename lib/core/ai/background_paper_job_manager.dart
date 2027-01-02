import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../models/celst_paper.dart';
import '../models/exam_result.dart';
import '../notifications/local_notification_service.dart';
import 'ai_paper_service.dart';

enum BackgroundJobStatus { running, succeeded, failed, cancelled }

ExamSection parseExamSectionKey(String section) {
  return switch (section.trim().toLowerCase()) {
    'part_a' => ExamSection.partA,
    'part_b' => ExamSection.partB,
    'part_c' => ExamSection.partC,
    _ => ExamSection.full,
  };
}

String examSectionKey(ExamSection section) {
  return switch (section) {
    ExamSection.partA => 'part_a',
    ExamSection.partB => 'part_b',
    ExamSection.partC => 'part_c',
    ExamSection.full => 'full',
  };
}

class ReadyAiPaperPrompt {
  final CelstPaper paper;
  final String section;
  final String jobId;

  const ReadyAiPaperPrompt({
    required this.paper,
    required this.section,
    this.jobId = '',
  });

  ExamSection get examSection => parseExamSectionKey(section);

  bool matches({String? jobId, String? paperId}) {
    final targetJob = jobId?.trim() ?? '';
    final targetPaper = paperId?.trim() ?? '';
    if (targetJob.isNotEmpty && this.jobId.isNotEmpty && this.jobId == targetJob) {
      return true;
    }
    if (targetPaper.isNotEmpty && paper.id.isNotEmpty && paper.id == targetPaper) {
      return true;
    }
    return false;
  }
}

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
/// - Persists an unhandled completed-paper prompt across OS background death so
///   returning to the app without tapping the system notification still prompts.
/// - Automatically ingests finished papers via [onPaperReady] without keeping
///   a sticky "已生成" banner on the Home screen.
class BackgroundPaperJobManager extends ChangeNotifier {
  static const String _activeCacheKey = 'opencelst_active_paper_job_v1';
  static const String _notifiedIdsKey = 'opencelst_notified_paper_jobs_v1';
  static const String _pendingPromptKey = 'opencelst_pending_paper_prompt_v1';

  final AiPaperService service;
  void Function(CelstPaper paper, String section, String jobId)? onPaperReady;
  void Function(String jobId)? onRemoteJobAcknowledged;
  VoidCallback? onJobSettled;
  final Future<void> Function({
    required String title,
    required String body,
    String? payload,
    String? tag,
  })? systemNotificationOverride;

  final List<BackgroundPaperJob> _jobs = [];
  final List<({CelstPaper paper, String section})> _completedPapers = [];
  final Set<String> _notifiedTerminalIds = {};
  final Set<String> _notifiedPaperIds = {};
  final Map<String, CelstPaper> _downloadedPapers = {};
  final Set<String> _dismissedIds = {};
  final Set<String> _ingestedPaperJobIds = {};
  final Set<String> _cachedActiveJobIds = {};
  final Set<String> _handledPromptKeys = {};
  final List<ReadyAiPaperPrompt> _pendingReadyPrompts = [];
  final Map<String, DateTime> _trackedStartedAt = {};
  final Map<String, String> _failureMessages = {};
  final List<({String jobId, String message})> _pendingFailurePrompts = [];
  Map<String, String>? _persistedPendingPromptMeta;
  int _activeForegroundDialogCount = 0;
  bool _initialSyncDone = false;
  bool _cacheLoaded = false;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  BackgroundPaperJobManager({
    required this.service,
    this.onPaperReady,
    this.onJobSettled,
    this.systemNotificationOverride,
  });

  /// Only active (running/queued) jobs are surfaced as a pinned Home banner.
  List<BackgroundPaperJob> get activeJobs => _jobs
      .where((j) => j.isActive && !_dismissedIds.contains(j.jobId))
      .toList(growable: false);

  /// Kept for compatibility: surfaces active jobs only (completed prompts removed).
  List<BackgroundPaperJob> get visibleJobs => activeJobs;

  bool get hasActiveJob => _jobs.any((j) => j.isActive);

  /// Session-scoped list of completed AI papers (newest-first, deduplicated by id).
  List<({CelstPaper paper, String section})> get completedPapers =>
      List.unmodifiable(_completedPapers);

  void _rememberCompletedPaper(CelstPaper paper, String section) {
    final resolvedSec = examSectionKey(parseExamSectionKey(section));
    _completedPapers.removeWhere((item) => item.paper.id == paper.id);
    _completedPapers.insert(0, (paper: paper, section: resolvedSec));
    if (_completedPapers.length > 20) {
      _completedPapers.removeRange(20, _completedPapers.length);
    }
  }

  ReadyAiPaperPrompt? get pendingReadyPrompt =>
      _pendingReadyPrompts.isEmpty ? null : _pendingReadyPrompts.first;

  bool get hasOpenGenerationDialog => _activeForegroundDialogCount > 0;

  void beginForegroundGenerationDialog() {
    _activeForegroundDialogCount += 1;
  }

  void endForegroundGenerationDialog() {
    if (_activeForegroundDialogCount > 0) {
      _activeForegroundDialogCount -= 1;
    }
    if (_activeForegroundDialogCount == 0 && _pendingReadyPrompts.isNotEmpty) {
      notifyListeners();
    }
  }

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

  bool _isPromptHandled({String? jobId, String? paperId}) {
    final j = jobId?.trim() ?? '';
    final p = paperId?.trim() ?? '';
    if (j.isNotEmpty && _handledPromptKeys.contains('job:$j')) return true;
    if (p.isNotEmpty && _handledPromptKeys.contains('paper:$p')) return true;
    return false;
  }

  void _recordHandledKeys({String? jobId, String? paperId}) {
    final j = jobId?.trim() ?? '';
    final p = paperId?.trim() ?? '';
    if (j.isNotEmpty) _handledPromptKeys.add('job:$j');
    if (p.isNotEmpty) _handledPromptKeys.add('paper:$p');
  }

  bool _matchesPersistedPendingMeta({String? jobId, String? paperId}) {
    final meta = _persistedPendingPromptMeta;
    if (meta == null) return false;
    final metaJob = meta['job_id'] ?? '';
    final metaPaper = meta['paper_id'] ?? '';
    final targetJob = jobId?.trim() ?? '';
    final targetPaper = paperId?.trim() ?? '';
    if (targetJob.isNotEmpty && metaJob.isNotEmpty && targetJob == metaJob) {
      return true;
    }
    if (targetPaper.isNotEmpty &&
        metaPaper.isNotEmpty &&
        targetPaper == metaPaper) {
      return true;
    }
    return false;
  }

  Future<void> _emitSystemNotification({
    required String title,
    required String body,
    String? payload,
    String? tag,
  }) async {
    final override = systemNotificationOverride;
    if (override != null) {
      await override(title: title, body: body, payload: payload, tag: tag);
      return;
    }
    await showLocalSystemNotification(
      title: title,
      body: body,
      payload: payload,
      tag: tag,
    );
  }

  Future<void> _persistPendingPromptMeta() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final meta = _persistedPendingPromptMeta;
      if (meta != null &&
          ((meta['job_id'] ?? '').isNotEmpty ||
              (meta['paper_id'] ?? '').isNotEmpty)) {
        await prefs.setString(_pendingPromptKey, jsonEncode(meta));
      } else {
        await prefs.remove(_pendingPromptKey);
      }
    } catch (_) {}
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
      final rawPending = prefs.getString(_pendingPromptKey);
      if (rawPending != null && rawPending.isNotEmpty) {
        final decoded = jsonDecode(rawPending);
        if (decoded is Map) {
          final jid = (decoded['job_id'] ?? '').toString().trim();
          final pid = (decoded['paper_id'] ?? '').toString().trim();
          final sec = (decoded['section'] ?? 'full').toString().trim();
          if ((jid.isNotEmpty || pid.isNotEmpty) &&
              !_isPromptHandled(jobId: jid, paperId: pid)) {
            _persistedPendingPromptMeta = {
              'job_id': jid,
              'paper_id': pid,
              'section': sec.isEmpty ? 'full' : sec,
            };
          }
        }
      }
      final rawActive = prefs.getString(_activeCacheKey);
      if (rawActive != null && rawActive.isNotEmpty) {
        final decoded = jsonDecode(rawActive);
        if (decoded is Map<String, dynamic>) {
          final cached = BackgroundPaperJob.fromCacheJson(decoded);
          if (cached != null && _jobs.isEmpty) {
            _cachedActiveJobIds.add(cached.jobId);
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
        await prefs.setString(
          _activeCacheKey,
          jsonEncode(active.first.toCacheJson()),
        );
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

  String _resolveJobIdForPaper(String paperId, String explicitJobId) {
    final jid = explicitJobId.trim();
    if (jid.isNotEmpty) return jid;
    if (paperId.trim().isEmpty) return '';
    for (final j in _jobs) {
      if (j.paperId == paperId && j.jobId.isNotEmpty) {
        return j.jobId;
      }
    }
    return '';
  }

  void trackStartedJob({
    required String jobId,
    String section = 'full',
    String difficulty = 'standard',
  }) {
    final jid = jobId.trim();
    if (jid.isEmpty) return;
    final resolvedSec = examSectionKey(parseExamSectionKey(section));
    _trackedStartedAt[jid] = DateTime.now();
    _cachedActiveJobIds.add(jid);
    if (!_jobs.any((j) => j.jobId == jid)) {
      _jobs.insert(
        0,
        BackgroundPaperJob(
          jobId: jid,
          paperId: '',
          section: resolvedSec,
          difficulty: difficulty,
          status: BackgroundJobStatus.running,
          progress: 4,
          message: '正在后台生成...',
        ),
      );
    }
    unawaited(_persistActiveAndNotified());
    notifyListeners();
  }

  void untrackCancelledJob(String jobId) {
    final jid = jobId.trim();
    if (jid.isEmpty) return;
    _cachedActiveJobIds.remove(jid);
    final beforeLen = _jobs.length;
    _jobs.removeWhere((j) => j.jobId == jid);
    if (_jobs.length != beforeLen) {
      unawaited(_persistActiveAndNotified());
      notifyListeners();
    }
  }

  bool _recordCompletedPaperInternal({
    required CelstPaper paper,
    required String section,
    String jobId = '',
    bool sendSystemNotification = true,
  }) {
    final resolvedSec = examSectionKey(parseExamSectionKey(section));
    _rememberCompletedPaper(paper, resolvedSec);
    final jid = _resolveJobIdForPaper(paper.id, jobId);
    if (jid.isNotEmpty) {
      _downloadedPapers[jid] = paper;
      _cachedActiveJobIds.remove(jid);
      _jobs.removeWhere((j) => j.jobId == jid && j.isActive);
    }

    final alreadyNotified =
        (jid.isNotEmpty && _notifiedTerminalIds.contains(jid)) ||
            (paper.id.isNotEmpty && _notifiedPaperIds.contains(paper.id));
    if (jid.isNotEmpty) _notifiedTerminalIds.add(jid);
    if (paper.id.isNotEmpty) _notifiedPaperIds.add(paper.id);

    if (sendSystemNotification && !alreadyNotified) {
      final payload = jsonEncode({
        'type': 'paper_ready',
        'jobId': jid,
        'paperId': paper.id,
        'section': resolvedSec,
      });
      final label = switch (resolvedSec) {
        'part_a' => 'Part A 专项题',
        'part_b' => 'Part B 专项题',
        'part_c' => 'Part C 专项题',
        _ => 'AI 模拟全卷',
      };
      unawaited(
        _emitSystemNotification(
          title: 'OpenCELST · $label已生成',
          body: paper.title.isNotEmpty
              ? '「${paper.title}」已就绪，点击进入考试。'
              : '云端试卷已生成完成，点击进入考试。',
          payload: payload,
          tag: 'opencelst-ai-gen',
        ),
      );
    }

    var promptChanged = false;
    final alreadyQueued =
        _pendingReadyPrompts.any((p) => p.matches(jobId: jid, paperId: paper.id));
    if (!_isPromptHandled(jobId: jid, paperId: paper.id) && !alreadyQueued) {
      _pendingReadyPrompts.add(
        ReadyAiPaperPrompt(paper: paper, section: resolvedSec, jobId: jid),
      );
      promptChanged = true;
      if (jid.isNotEmpty) {
        _persistedPendingPromptMeta = {
          'job_id': jid,
          'paper_id': paper.id,
          'section': resolvedSec,
        };
        unawaited(_persistPendingPromptMeta());
      }
    }
    return promptChanged;
  }

  /// Records a completed AI paper (from foreground generation or tests), emits
  /// a deduplicated system notification, and queues an in-app entry prompt if
  /// not already handled.
  void recordCompletedPaper({
    required CelstPaper paper,
    required String section,
    String jobId = '',
    bool sendSystemNotification = true,
  }) {
    _recordCompletedPaperInternal(
      paper: paper,
      section: section,
      jobId: jobId,
      sendSystemNotification: sendSystemNotification,
    );
    unawaited(_persistActiveAndNotified());
    notifyListeners();
  }

  /// Marks a ready-paper prompt as handled (e.g. user tapped the system
  /// notification or saw the in-app prompt) so it will never pop again.
  void markPromptHandled({String? jobId, String? paperId}) {
    final j = jobId?.trim() ?? '';
    final p = paperId?.trim() ?? '';
    if (j.isEmpty && p.isEmpty) return;
    _recordHandledKeys(jobId: j, paperId: p);
    var changed = false;
    _pendingReadyPrompts.removeWhere((item) {
      if (item.matches(jobId: j, paperId: p)) {
        _recordHandledKeys(jobId: item.jobId, paperId: item.paper.id);
        changed = true;
        return true;
      }
      return false;
    });
    if (_matchesPersistedPendingMeta(jobId: j, paperId: p)) {
      _persistedPendingPromptMeta = null;
      unawaited(_persistPendingPromptMeta());
      changed = true;
    }
    if (changed) {
      if (j.isNotEmpty) {
        unawaited(service.ackJobById(j));
      }
      notifyListeners();
    }
  }

  ({String jobId, String message})? get pendingFailurePrompt =>
      _pendingFailurePrompts.isEmpty ? null : _pendingFailurePrompts.first;

  ({String jobId, String message})? takeNextPendingFailurePrompt() {
    if (_pendingFailurePrompts.isEmpty) return null;
    final p = _pendingFailurePrompts.removeAt(0);
    _recordHandledKeys(jobId: p.jobId);
    unawaited(service.ackJobById(p.jobId));
    notifyListeners();
    return p;
  }

  /// Dequeues the next pending ready-paper prompt and marks it handled.
  ReadyAiPaperPrompt? takeNextPendingReadyPrompt({bool ackRemote = true}) {
    if (_pendingReadyPrompts.isEmpty) return null;
    final prompt = _pendingReadyPrompts.removeAt(0);
    _recordHandledKeys(jobId: prompt.jobId, paperId: prompt.paper.id);
    if (ackRemote && prompt.jobId.isNotEmpty) {
      unawaited(service.ackJobById(prompt.jobId));
    }
    if (_matchesPersistedPendingMeta(
      jobId: prompt.jobId,
      paperId: prompt.paper.id,
    )) {
      _persistedPendingPromptMeta = null;
      unawaited(_persistPendingPromptMeta());
    }
    notifyListeners();
    return prompt;
  }

  void startWatching() {
    unawaited(requestLocalNotificationPermission());
    unawaited(loadCachedSnapshot().then((_) => syncNow()));
    _ensureTimer();
  }

  void stopWatching() {
    _pollTimer?.cancel();
    _pollTimer = null;
  }

  void stopAndClear() {
    _pollTimer?.cancel();
    _pollTimer = null;
    _jobs.clear();
    _completedPapers.clear();
    _downloadedPapers.clear();
    _dismissedIds.clear();
    _ingestedPaperJobIds.clear();
    _cachedActiveJobIds.clear();
    _handledPromptKeys.clear();
    _notifiedPaperIds.clear();
    _pendingReadyPrompts.clear();
    _persistedPendingPromptMeta = null;
    _activeForegroundDialogCount = 0;
    _initialSyncDone = false;
    unawaited(_persistActiveAndNotified());
    unawaited(_persistPendingPromptMeta());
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
      if (_disposed || rawList == null) return;
      final next = <BackgroundPaperJob>[];
      for (final raw in rawList) {
        final jid = (raw['job_id'] ?? '').toString().trim();
        if (jid.isEmpty) continue;
        final isAcked = raw['acknowledged'] == true;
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
        if (isAcked &&
            (status == BackgroundJobStatus.succeeded ||
                status == BackgroundJobStatus.failed)) {
          _dismissedIds.add(jid);
          _notifiedTerminalIds.add(jid);
          _pendingReadyPrompts.removeWhere((p) => p.jobId == jid);
          _pendingFailurePrompts.removeWhere((p) => p.jobId == jid);
          onRemoteJobAcknowledged?.call(jid);
          continue;
        }
        final pct = ((raw['progress'] as num?)?.toInt() ?? 0).clamp(0, 100);
        final msg = (raw['message'] ?? '').toString().trim();
        final err = raw['error']?.toString().trim();

        final isNewlyCompleted =
            _initialSyncDone || _cachedActiveJobIds.contains(jid);
        final isPersistedPending =
            _matchesPersistedPendingMeta(jobId: jid, paperId: pid);

        CelstPaper? paper = _downloadedPapers[jid];
        if (status == BackgroundJobStatus.succeeded &&
            paper == null &&
            (!_notifiedTerminalIds.contains(jid) || isPersistedPending)) {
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
          _rememberCompletedPaper(paper, sec);
          onPaperReady?.call(paper, sec, jid);
        }

        if (status == BackgroundJobStatus.succeeded && paper != null) {
          if (!_notifiedTerminalIds.contains(jid)) {
            if (isNewlyCompleted) {
              onJobSettled?.call();
              _recordCompletedPaperInternal(
                paper: paper,
                section: sec,
                jobId: jid,
                sendSystemNotification: true,
              );
            } else {
              _notifiedTerminalIds.add(jid);
              if (pid.isNotEmpty) _notifiedPaperIds.add(pid);
              if (paper.id.isNotEmpty) _notifiedPaperIds.add(paper.id);
            }
          } else if (isPersistedPending) {
            _persistedPendingPromptMeta = null;
            unawaited(_persistPendingPromptMeta());
            _recordCompletedPaperInternal(
              paper: paper,
              section: sec,
              jobId: jid,
              sendSystemNotification: false,
            );
          }
        } else if (status == BackgroundJobStatus.succeeded &&
            paper == null &&
            !_notifiedTerminalIds.contains(jid)) {
          _notifiedTerminalIds.add(jid);
          final failMsg = '试卷生成已完成，但下载导入失败，请检查网络后重试。';
          _failureMessages[jid] = failMsg;
          _pendingFailurePrompts.add((jobId: jid, message: failMsg));
          onJobSettled?.call();
          if (isNewlyCompleted) {
            unawaited(
              _emitSystemNotification(
                title: 'OpenCELST · 试卷导入失败',
                body: failMsg,
                tag: 'opencelst-ai-gen',
              ),
            );
          }
        } else if (status == BackgroundJobStatus.failed &&
            !_notifiedTerminalIds.contains(jid)) {
          _notifiedTerminalIds.add(jid);
          final failMsg = (err != null && err.isNotEmpty)
              ? err
              : '云端生成任务未完成，请稍后重试。';
          _failureMessages[jid] = failMsg;
          _pendingFailurePrompts.add((jobId: jid, message: failMsg));
          onJobSettled?.call();
          if (isNewlyCompleted) {
            unawaited(
              _emitSystemNotification(
                title: 'OpenCELST · AI 生成失败',
                body: failMsg,
                tag: 'opencelst-ai-gen',
              ),
            );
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

      final now = DateTime.now();
      for (final prev in _jobs) {
        if (!prev.isActive) continue;
        final startedAt = _trackedStartedAt[prev.jobId];
        if (startedAt != null &&
            now.difference(startedAt) < const Duration(seconds: 12) &&
            !next.any((j) => j.jobId == prev.jobId) &&
            !_dismissedIds.contains(prev.jobId)) {
          next.add(prev);
        }
      }
      _jobs
        ..clear()
        ..addAll(next.take(6));
      _initialSyncDone = true;
      _cachedActiveJobIds.clear();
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
    unawaited(service.ackJobById(jobId));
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
