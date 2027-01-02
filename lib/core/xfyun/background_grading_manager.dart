import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

import '../auth/auth_http_client.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';

enum GradingQueueStatus { queued, active, uploading, succeeded, failed, cancelled }

class BackgroundGradingJob {
  final String ticketId;
  final String paperId;
  final String paperTitle;
  final GradingQueueStatus status;
  final int aheadCount;
  final int position;
  final String? error;
  final CelstPaper? paper;
  final ExamRecord? completedRecord;
  final bool acknowledged;

  const BackgroundGradingJob({
    required this.ticketId,
    required this.paperId,
    required this.paperTitle,
    required this.status,
    this.aheadCount = 0,
    this.position = 0,
    this.error,
    this.paper,
    this.completedRecord,
    this.acknowledged = false,
  });

  bool get isWaitingOrActive =>
      status == GradingQueueStatus.queued ||
      status == GradingQueueStatus.active ||
      status == GradingQueueStatus.uploading;

  String get displayLabel {
    switch (status) {
      case GradingQueueStatus.queued:
        return aheadCount > 0
            ? '排队评分中 · 前方 $aheadCount 人'
            : '排队评分中 · 即将上传';
      case GradingQueueStatus.active:
      case GradingQueueStatus.uploading:
        return '正在上传并评分...';
      case GradingQueueStatus.succeeded:
        return '评分完成，点击查看';
      case GradingQueueStatus.failed:
        return (error != null && error!.isNotEmpty) ? error! : '评分失败';
      case GradingQueueStatus.cancelled:
        return '已取消';
    }
  }
}

/// Manages queued speech evaluation jobs so recordings stay buffered locally
/// while waiting for one of the VPS's 2 concurrent grading slots (up to 50 queued).
class BackgroundGradingManager extends ChangeNotifier {
  static final BackgroundGradingManager shared = BackgroundGradingManager();

  String _apiBaseUrl = '';
  String? Function()? _authTokenProvider;
  http.Client? _httpClient;
  Timer? _pollTimer;
  bool _polling = false;
  bool _disposed = false;

  final List<BackgroundGradingJob> _jobs = <BackgroundGradingJob>[];
  final Map<String, Future<ExamRecord> Function()> _pendingUploads = {};
  final Set<String> _startedUploads = <String>{};
  void Function(BackgroundGradingJob job)? onGradingReady;

  List<BackgroundGradingJob> get visibleJobs =>
      _jobs.where((j) => !j.acknowledged && j.status != GradingQueueStatus.cancelled).toList();

  bool get isConfigured => _apiBaseUrl.isNotEmpty;

  bool get hasVisibleJobs => visibleJobs.isNotEmpty;

  void configure({
    required String apiBaseUrl,
    String? Function()? authTokenProvider,
    http.Client? httpClient,
  }) {
    _apiBaseUrl = apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    _authTokenProvider = authTokenProvider;
    _httpClient = httpClient;
  }

  Map<String, String> _headers() {
    final tok = _authTokenProvider?.call()?.trim() ?? '';
    return <String, String>{
      'Content-Type': 'application/json',
      if (tok.isNotEmpty) 'Authorization': 'Bearer $tok',
    };
  }

  Future<BackgroundGradingJob?> enqueueAndRun({
    required CelstPaper paper,
    required Future<ExamRecord> Function() runUploadAndGrade,
  }) async {
    if (_apiBaseUrl.isEmpty) {
      // Offline / no backend configured -> grade directly.
      final rec = await runUploadAndGrade();
      final job = BackgroundGradingJob(
        ticketId: 'local-${DateTime.now().millisecondsSinceEpoch}',
        paperId: paper.id,
        paperTitle: paper.title,
        status: GradingQueueStatus.succeeded,
        paper: paper,
        completedRecord: rec,
      );
      _jobs.insert(0, job);
      notifyListeners();
      onGradingReady?.call(job);
      return job;
    }

    final owns = _httpClient == null;
    final client = _httpClient ?? createAuthHttpClient();
    try {
      final resp = await client
          .post(
            Uri.parse('$_apiBaseUrl/api/speech/queue/enqueue'),
            headers: _headers(),
            body: jsonEncode(<String, String>{
              'paper_id': paper.id,
              'paper_title': paper.title,
            }),
          )
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode != 200) return null;
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
      if (decoded is! Map || decoded['ok'] != true || decoded['ticket'] is! Map) {
        return null;
      }
      final t = Map<String, dynamic>.from(decoded['ticket'] as Map);
      final tid = (t['ticket_id'] ?? '').toString();
      if (tid.isEmpty) return null;
      final st = _parseStatus(t['status']?.toString());
      final job = BackgroundGradingJob(
        ticketId: tid,
        paperId: paper.id,
        paperTitle: paper.title,
        status: st,
        aheadCount: (t['queue_ahead'] as num?)?.toInt() ?? 0,
        position: (t['queue_position'] as num?)?.toInt() ?? 0,
        paper: paper,
      );
      _jobs.removeWhere((e) => e.ticketId == tid);
      _jobs.insert(0, job);
      _pendingUploads[tid] = runUploadAndGrade;
      notifyListeners();
      _ensureTimer();
      if (st == GradingQueueStatus.active) {
        unawaited(_startUploadIfReady(tid));
      }
      return job;
    } catch (_) {
      return null;
    } finally {
      if (owns) client.close();
    }
  }

  GradingQueueStatus _parseStatus(String? raw) {
    switch ((raw ?? '').trim().toLowerCase()) {
      case 'active':
        return GradingQueueStatus.active;
      case 'completed':
        return GradingQueueStatus.succeeded;
      case 'failed':
        return GradingQueueStatus.failed;
      case 'cancelled':
        return GradingQueueStatus.cancelled;
      default:
        return GradingQueueStatus.queued;
    }
  }

  void _ensureTimer() {
    _pollTimer?.cancel();
    _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) {
      if (_disposed) return;
      unawaited(_pollOnce());
    });
  }

  Future<void> _pollOnce() async {
    if (_polling || _disposed || _apiBaseUrl.isEmpty) return;
    final activeIds = _jobs
        .where((j) =>
            j.status == GradingQueueStatus.queued ||
            j.status == GradingQueueStatus.active)
        .map((j) => j.ticketId)
        .toList();
    if (activeIds.isEmpty) {
      _pollTimer?.cancel();
      _pollTimer = null;
      return;
    }
    _polling = true;
    final owns = _httpClient == null;
    final client = _httpClient ?? createAuthHttpClient();
    try {
      for (final tid in activeIds) {
        if (_disposed) break;
        final resp = await client
            .get(
              Uri.parse('$_apiBaseUrl/api/speech/queue/status/${Uri.encodeComponent(tid)}'),
              headers: _headers(),
            )
            .timeout(const Duration(seconds: 8));
        if (resp.statusCode != 200) continue;
        final decoded = jsonDecode(utf8.decode(resp.bodyBytes));
        if (decoded is! Map || decoded['ticket'] is! Map) continue;
        final t = Map<String, dynamic>.from(decoded['ticket'] as Map);
        final st = _parseStatus(t['status']?.toString());
        final idx = _jobs.indexWhere((e) => e.ticketId == tid);
        if (idx == -1) continue;
        final cur = _jobs[idx];
        _jobs[idx] = BackgroundGradingJob(
          ticketId: tid,
          paperId: cur.paperId,
          paperTitle: cur.paperTitle,
          status: _startedUploads.contains(tid) && st == GradingQueueStatus.active
              ? GradingQueueStatus.uploading
              : st,
          aheadCount: (t['queue_ahead'] as num?)?.toInt() ?? 0,
          position: (t['queue_position'] as num?)?.toInt() ?? 0,
          error: t['error']?.toString(),
          paper: cur.paper,
          completedRecord: cur.completedRecord,
          acknowledged: t['acknowledged'] == true || cur.acknowledged,
        );
        if (st == GradingQueueStatus.active && !_startedUploads.contains(tid)) {
          unawaited(_startUploadIfReady(tid));
        }
      }
      notifyListeners();
    } catch (_) {
    } finally {
      if (owns) client.close();
      _polling = false;
    }
  }

  Future<void> _startUploadIfReady(String tid) async {
    if (_startedUploads.contains(tid)) return;
    final uploader = _pendingUploads.remove(tid);
    if (uploader == null) return;
    _startedUploads.add(tid);
    final idx = _jobs.indexWhere((e) => e.ticketId == tid);
    if (idx != -1) {
      final cur = _jobs[idx];
      _jobs[idx] = BackgroundGradingJob(
        ticketId: cur.ticketId,
        paperId: cur.paperId,
        paperTitle: cur.paperTitle,
        status: GradingQueueStatus.uploading,
        paper: cur.paper,
      );
      notifyListeners();
    }
    try {
      final rec = await uploader();
      await _reportComplete(tid, ok: true, recordId: rec.id);
      if (_disposed) return;
      final i2 = _jobs.indexWhere((e) => e.ticketId == tid);
      if (i2 != -1) {
        final cur = _jobs[i2];
        final doneJob = BackgroundGradingJob(
          ticketId: cur.ticketId,
          paperId: cur.paperId,
          paperTitle: cur.paperTitle,
          status: GradingQueueStatus.succeeded,
          paper: cur.paper,
          completedRecord: rec,
        );
        _jobs[i2] = doneJob;
        notifyListeners();
        onGradingReady?.call(doneJob);
      }
    } catch (e) {
      await _reportComplete(tid, ok: false, error: '评分上传失败，请重试');
      if (_disposed) return;
      final i2 = _jobs.indexWhere((e) => e.ticketId == tid);
      if (i2 != -1) {
        final cur = _jobs[i2];
        _jobs[i2] = BackgroundGradingJob(
          ticketId: cur.ticketId,
          paperId: cur.paperId,
          paperTitle: cur.paperTitle,
          status: GradingQueueStatus.failed,
          error: '评分上传失败，请重试',
          paper: cur.paper,
        );
        notifyListeners();
      }
    }
  }

  Future<void> _reportComplete(
    String tid, {
    required bool ok,
    String recordId = '',
    String error = '',
  }) async {
    if (_apiBaseUrl.isEmpty) return;
    final owns = _httpClient == null;
    final client = _httpClient ?? createAuthHttpClient();
    try {
      await client
          .post(
            Uri.parse('$_apiBaseUrl/api/speech/queue/complete/${Uri.encodeComponent(tid)}'),
            headers: _headers(),
            body: jsonEncode(<String, dynamic>{
              'ok': ok,
              'record_id': recordId,
              'error': error,
            }),
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {
    } finally {
      if (owns) client.close();
    }
  }

  Future<void> acknowledge(String ticketId) async {
    final idx = _jobs.indexWhere((e) => e.ticketId == ticketId);
    if (idx != -1) {
      final cur = _jobs[idx];
      _jobs[idx] = BackgroundGradingJob(
        ticketId: cur.ticketId,
        paperId: cur.paperId,
        paperTitle: cur.paperTitle,
        status: cur.status,
        error: cur.error,
        paper: cur.paper,
        completedRecord: cur.completedRecord,
        acknowledged: true,
      );
      notifyListeners();
    }
    if (_apiBaseUrl.isEmpty || ticketId.startsWith('local-')) return;
    final owns = _httpClient == null;
    final client = _httpClient ?? createAuthHttpClient();
    try {
      await client
          .post(
            Uri.parse('$_apiBaseUrl/api/speech/queue/ack/${Uri.encodeComponent(ticketId)}'),
            headers: _headers(),
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {
    } finally {
      if (owns) client.close();
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _pollTimer?.cancel();
    super.dispose();
  }
}
