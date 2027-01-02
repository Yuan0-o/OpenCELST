import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../auth/auth_controller.dart';
import '../fonts/glyph_guard.dart';
import '../models/exam_result.dart';

enum ScoreTier {
  excellent('优秀', 0.85),
  good('良好', 0.70),
  pass('及格', 0.60),
  improve('待提升', 0.0);

  final String label;
  final double minRatio;
  const ScoreTier(this.label, this.minRatio);

  static ScoreTier fromRatio(double ratio) {
    if (ratio >= 0.85) return ScoreTier.excellent;
    if (ratio >= 0.70) return ScoreTier.good;
    if (ratio >= 0.60) return ScoreTier.pass;
    return ScoreTier.improve;
  }
}

class HistoryQuestionSnapshot {
  final String label;
  final String prompt;
  final String transcript;
  final double score;
  final double fullScore;
  final List<String> keyPointsHit;
  final List<String> keyPointsMissed;
  final String feedback;
  final String referenceAnswer;
  final bool hasError;

  const HistoryQuestionSnapshot({
    required this.label,
    required this.prompt,
    required this.transcript,
    required this.score,
    required this.fullScore,
    this.keyPointsHit = const [],
    this.keyPointsMissed = const [],
    this.feedback = '',
    this.referenceAnswer = '',
    this.hasError = false,
  });

  factory HistoryQuestionSnapshot.fromOpenResult(OpenQuestionResult q) =>
      HistoryQuestionSnapshot(
        label: q.label,
        prompt: q.prompt,
        transcript: q.transcript,
        score: q.score,
        fullScore: q.fullScore,
        keyPointsHit: q.keyPointsHit,
        keyPointsMissed: q.keyPointsMissed,
        feedback: q.feedback,
        referenceAnswer: q.referenceAnswer,
        hasError: q.hasError,
      );

  factory HistoryQuestionSnapshot.fromJson(Map<String, dynamic> j) =>
      HistoryQuestionSnapshot(
        label: (j['label'] ?? '').toString(),
        prompt: (j['prompt'] ?? '').toString(),
        transcript: (j['transcript'] ?? '').toString(),
        score: (j['score'] as num?)?.toDouble() ?? 0.0,
        fullScore: (j['full_score'] as num?)?.toDouble() ?? 0.0,
        keyPointsHit: (j['hit'] as List?)?.map((e) => e.toString()).toList() ?? const [],
        keyPointsMissed: (j['missed'] as List?)?.map((e) => e.toString()).toList() ?? const [],
        feedback: (j['feedback'] ?? '').toString(),
        referenceAnswer: (j['ref'] ?? '').toString(),
        hasError: j['has_error'] == true,
      );

  Map<String, dynamic> toJson() => {
        'label': label,
        'prompt': prompt,
        'transcript': transcript,
        'score': score,
        'full_score': fullScore,
        if (keyPointsHit.isNotEmpty) 'hit': keyPointsHit,
        if (keyPointsMissed.isNotEmpty) 'missed': keyPointsMissed,
        if (feedback.isNotEmpty) 'feedback': feedback,
        if (referenceAnswer.isNotEmpty) 'ref': referenceAnswer,
        if (hasError) 'has_error': true,
      };
}

class HistoryWordSnapshot {
  final String word;
  final double score;
  final String phonemeNote;
  final String ipaHint;
  final bool isMissed;

  const HistoryWordSnapshot({
    required this.word,
    required this.score,
    this.phonemeNote = '',
    this.ipaHint = '',
    this.isMissed = false,
  });

  factory HistoryWordSnapshot.fromWordEval(WordEvalResult w) =>
      HistoryWordSnapshot(
        word: w.word,
        score: w.score,
        phonemeNote: w.phonemeNote,
        ipaHint: w.ipaHint,
        isMissed: w.isMissed,
      );

  factory HistoryWordSnapshot.fromJson(Map<String, dynamic> j) =>
      HistoryWordSnapshot(
        word: (j['w'] ?? '').toString(),
        score: (j['s'] as num?)?.toDouble() ?? 0.0,
        phonemeNote: (j['n'] ?? '').toString(),
        ipaHint: (j['i'] ?? '').toString(),
        isMissed: j['m'] == true,
      );

  Map<String, dynamic> toJson() => {
        'w': word,
        's': score,
        if (phonemeNote.isNotEmpty) 'n': phonemeNote,
        if (ipaHint.isNotEmpty) 'i': ipaHint,
        if (isMissed) 'm': true,
      };

  WordEvalResult toWordEval() => WordEvalResult(
        word: word,
        score: score,
        dpMessage: isMissed ? 16 : 0,
        phonemeNote: phonemeNote,
        ipaHint: ipaHint,
      );
}

class ExamHistoryEntry {
  final String id;
  final ExamSection section;
  final String paperId;
  final String paperTitle;
  final String? paperSourceType;
  final String? paperSourceLabel;
  final double score20;
  final double score60;
  final double partA;
  final double partB;
  final double partC;
  final double partAAccuracy;
  final double partAFluency;
  final double partAIntegrity;
  final String partAStatusNote;
  final List<HistoryWordSnapshot> partAWords;
  final List<HistoryQuestionSnapshot> partBItems;
  final HistoryQuestionSnapshot? partCItem;
  final List<double> attemptScores;
  final int elapsedMs;
  final DateTime createdAt;
  final bool synced;
  final bool archived;

  const ExamHistoryEntry({
    required this.id,
    this.section = ExamSection.full,
    required this.paperId,
    required this.paperTitle,
    this.paperSourceType,
    this.paperSourceLabel,
    required this.score20,
    required this.score60,
    required this.partA,
    required this.partB,
    required this.partC,
    this.partAAccuracy = 0,
    this.partAFluency = 0,
    this.partAIntegrity = 0,
    this.partAStatusNote = '',
    this.partAWords = const [],
    this.partBItems = const [],
    this.partCItem,
    this.attemptScores = const [],
    this.elapsedMs = 0,
    required this.createdAt,
    this.synced = false,
    this.archived = false,
  });

  String get displaySourceLabel {
    if (paperSourceLabel != null && paperSourceLabel!.trim().isNotEmpty) {
      return paperSourceLabel!.trim();
    }
    return switch (paperSourceType) {
      'real' => '历年真题',
      'online_feed' => '在线精选',
      'ai' => 'AI 生成',
      'custom_zip' => '自定义导入',
      _ => paperId.startsWith('online-')
          ? '在线精选'
          : (paperId.startsWith('ai-') || paperId.startsWith('gen-')
              ? 'AI 生成'
              : (RegExp(r'^20\d{2}-[A-Z]$').hasMatch(paperId) ? '历年真题' : '本地试卷')),
    };
  }

  double get effectiveScore => switch (section) {
        ExamSection.full => score60.clamp(0, 60),
        ExamSection.partA => partA.clamp(0, 20),
        ExamSection.partB => partB.clamp(0, 16),
        ExamSection.partC => partC.clamp(0, 24),
      };

  double get effectiveFullScore => section.fullScore;

  double get ratio => effectiveFullScore > 0
      ? (effectiveScore / effectiveFullScore).clamp(0.0, 1.0)
      : 0.0;

  double get percent => ratio * 100.0;

  ScoreTier get tier => ScoreTier.fromRatio(ratio);

  double get displayScore20 =>
      section == ExamSection.full ? score20 : (ratio * 20.0);

  ExamRecord toExamRecord() => ExamRecord(
        id: id,
        section: section,
        paperId: paperId,
        paperTitle: paperTitle,
        paperSourceType: paperSourceType,
        paperSourceLabel: paperSourceLabel,
        candidateNo: '',
        finishedAt: createdAt,
        elapsedMs: elapsedMs,
        partA: PartAResult(
          score20: partA,
          accuracy: partAAccuracy,
          fluency: partAFluency,
          integrity: partAIntegrity,
          statusNote: partAStatusNote,
          words: partAWords.map((w) => w.toWordEval()).toList(),
        ),
        partBQuestions: partBItems
            .map(
              (q) => OpenQuestionResult(
                label: q.label,
                prompt: q.prompt,
                transcript: q.transcript,
                score: q.score,
                fullScore: q.fullScore,
                keyPointsHit: q.keyPointsHit,
                keyPointsMissed: q.keyPointsMissed,
                feedback: q.feedback,
                referenceAnswer: q.referenceAnswer,
                hasError: q.hasError,
              ),
            )
            .toList(),
        partC: partCItem != null
            ? OpenQuestionResult(
                label: partCItem!.label,
                prompt: partCItem!.prompt,
                transcript: partCItem!.transcript,
                score: partCItem!.score,
                fullScore: partCItem!.fullScore,
                keyPointsHit: partCItem!.keyPointsHit,
                keyPointsMissed: partCItem!.keyPointsMissed,
                feedback: partCItem!.feedback,
                referenceAnswer: partCItem!.referenceAnswer,
                hasError: partCItem!.hasError,
              )
            : const OpenQuestionResult(
                label: 'Part C',
                prompt: '',
                transcript: '',
                score: 0,
                fullScore: 24,
              ),
      );

  ExamHistoryEntry copyWith({
    String? id,
    bool? synced,
    bool? archived,
    String? paperSourceType,
    String? paperSourceLabel,
    List<double>? attemptScores,
  }) =>
      ExamHistoryEntry(
        id: id ?? this.id,
        section: section,
        paperId: paperId,
        paperTitle: paperTitle,
        paperSourceType: paperSourceType ?? this.paperSourceType,
        paperSourceLabel: paperSourceLabel ?? this.paperSourceLabel,
        score20: score20,
        score60: score60,
        partA: partA,
        partB: partB,
        partC: partC,
        partAAccuracy: partAAccuracy,
        partAFluency: partAFluency,
        partAIntegrity: partAIntegrity,
        partAStatusNote: partAStatusNote,
        partAWords: partAWords,
        partBItems: partBItems,
        partCItem: partCItem,
        attemptScores: attemptScores ?? this.attemptScores,
        elapsedMs: elapsedMs,
        createdAt: createdAt,
        synced: synced ?? this.synced,
        archived: archived ?? this.archived,
      );

  factory ExamHistoryEntry.fromExamRecord(
    ExamRecord record, {
    String? idOverride,
    bool synced = false,
  }) {
    final safeId = (idOverride != null && idOverride.isNotEmpty)
        ? idOverride
        : (record.id.isNotEmpty
            ? record.id
            : 'rec-${record.finishedAt.millisecondsSinceEpoch}');
    return ExamHistoryEntry(
      id: safeId,
      section: record.section,
      paperId: record.paperId,
      paperTitle: record.paperTitle,
      paperSourceType: record.paperSourceType,
      paperSourceLabel: record.paperSourceLabel,
      score20: record.gaokaoScore20.toDouble(),
      score60: record.rawTotal60,
      partA: record.partA.score20,
      partB: record.partBScore16,
      partC: record.partC.score,
      partAAccuracy: record.partA.accuracy,
      partAFluency: record.partA.fluency,
      partAIntegrity: record.partA.integrity,
      partAStatusNote: record.partA.statusNote,
      partAWords: record.partA.words
          .map(HistoryWordSnapshot.fromWordEval)
          .toList(),
      partBItems: record.partBQuestions
          .map(HistoryQuestionSnapshot.fromOpenResult)
          .toList(),
      partCItem: (record.section == ExamSection.full ||
              record.section == ExamSection.partC)
          ? HistoryQuestionSnapshot.fromOpenResult(record.partC)
          : null,
      elapsedMs: record.elapsedMs,
      createdAt: record.finishedAt.toLocal(),
      synced: synced,
    );
  }

  factory ExamHistoryEntry.fromServerJson(Map<String, dynamic> j) {
    final rawDetails = j['details'];
    final details = rawDetails is Map<String, dynamic>
        ? rawDetails
        : (rawDetails is Map ? Map<String, dynamic>.from(rawDetails) : <String, dynamic>{});
    final section = ExamSection.fromCode(details['section']?.toString());
    final rawW = details['part_a_words'];
    final partAWords = rawW is List
        ? rawW
            .whereType<Map>()
            .map((e) => HistoryWordSnapshot.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <HistoryWordSnapshot>[];
    final rawScores = details['attempt_scores'];
    final attemptScores = rawScores is List
        ? rawScores.whereType<num>().map((e) => e.toDouble()).toList()
        : const <double>[];
    final rawB = details['part_b_items'];
    final partBItems = rawB is List
        ? rawB
            .whereType<Map>()
            .map((e) => HistoryQuestionSnapshot.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <HistoryQuestionSnapshot>[];
    final rawC = details['part_c_item'];
    final partCItem = rawC is Map
        ? HistoryQuestionSnapshot.fromJson(Map<String, dynamic>.from(rawC))
        : null;
    final parsedDt = DateTime.tryParse((j['created_at'] ?? '').toString())?.toLocal() ??
        DateTime.now();
    return ExamHistoryEntry(
      id: (j['id'] ?? '').toString(),
      section: section,
      paperId: (j['paper_id'] ?? '').toString(),
      paperTitle: (j['paper_title'] ?? '').toString(),
      paperSourceType: details['paper_source_type']?.toString(),
      paperSourceLabel: details['paper_source_label']?.toString(),
      score20: (j['score_20'] as num?)?.toDouble() ?? 0.0,
      score60: (j['score_60'] as num?)?.toDouble() ?? 0.0,
      partA: (j['part_a'] as num?)?.toDouble() ?? 0.0,
      partB: (j['part_b'] as num?)?.toDouble() ?? 0.0,
      partC: (j['part_c'] as num?)?.toDouble() ?? 0.0,
      partAAccuracy: (details['part_a_acc'] as num?)?.toDouble() ?? 0.0,
      partAFluency: (details['part_a_flu'] as num?)?.toDouble() ?? 0.0,
      partAIntegrity: (details['part_a_int'] as num?)?.toDouble() ?? 0.0,
      partAStatusNote: (details['part_a_note'] ?? '').toString(),
      partAWords: partAWords,
      partBItems: partBItems,
      partCItem: partCItem,
      attemptScores: attemptScores,
      elapsedMs: (details['elapsed_ms'] as num?)?.toInt() ?? 0,
      createdAt: parsedDt,
      synced: j['synced'] is bool ? (j['synced'] as bool) : true,
      archived: details['archived'] == true,
    );
  }

  Map<String, dynamic> toServerPayload() {
    final details = <String, dynamic>{
      'section': section.code,
      'elapsed_ms': elapsedMs,
      if (paperSourceType != null && paperSourceType!.isNotEmpty)
        'paper_source_type': paperSourceType,
      if (paperSourceLabel != null && paperSourceLabel!.isNotEmpty)
        'paper_source_label': paperSourceLabel,
      if (archived) 'archived': true,
      if (partAAccuracy > 0) 'part_a_acc': partAAccuracy,
      if (partAFluency > 0) 'part_a_flu': partAFluency,
      if (partAIntegrity > 0) 'part_a_int': partAIntegrity,
      if (partAStatusNote.isNotEmpty) 'part_a_note': _truncate(partAStatusNote, 300),
      if (partAWords.isNotEmpty)
        'part_a_words': partAWords.map((e) => e.toJson()).toList(),
      if (partBItems.isNotEmpty)
        'part_b_items': partBItems.map((e) => e.toJson()).toList(),
      if (partCItem != null) 'part_c_item': partCItem!.toJson(),
      if (attemptScores.isNotEmpty) 'attempt_scores': attemptScores,
    };
    return {
      'id': id,
      'paper_id': paperId,
      'paper_title': paperTitle,
      'score_20': score20,
      'score_60': score60,
      'part_a': partA,
      'part_b': partB,
      'part_c': partC,
      'details': details,
      'created_at': createdAt.toUtc().toIso8601String(),
    };
  }

  Map<String, dynamic> toLocalJson() => {
        ...toServerPayload(),
        'synced': synced,
      };

  static String _truncate(String s, int maxLen) =>
      s.length <= maxLen ? s : '${s.substring(0, maxLen - 1)}…';
}

class HistorySummaryStats {
  final int totalCount;
  final int fullCount;
  final int partACount;
  final int partBCount;
  final int partCCount;
  final double bestPercent;
  final double bestFullScore20;
  final double recentAvgPercent;
  final double trendDeltaPercent;
  final int totalElapsedMs;
  final int streakDays;
  final double? avgPartARatio;
  final double? avgPartBRatio;
  final double? avgPartCRatio;
  final ExamSection? weakestSection;
  final Map<ScoreTier, int> tierCounts;

  const HistorySummaryStats({
    required this.totalCount,
    required this.fullCount,
    required this.partACount,
    required this.partBCount,
    required this.partCCount,
    required this.bestPercent,
    required this.bestFullScore20,
    required this.recentAvgPercent,
    required this.trendDeltaPercent,
    required this.totalElapsedMs,
    required this.streakDays,
    this.avgPartARatio,
    this.avgPartBRatio,
    this.avgPartCRatio,
    this.weakestSection,
    required this.tierCounts,
  });

  static HistorySummaryStats compute(List<ExamHistoryEntry> entries) {
    final tierCounts = <ScoreTier, int>{
      for (final t in ScoreTier.values) t: 0,
    };
    if (entries.isEmpty) {
      return HistorySummaryStats(
        totalCount: 0,
        fullCount: 0,
        partACount: 0,
        partBCount: 0,
        partCCount: 0,
        bestPercent: 0,
        bestFullScore20: 0,
        recentAvgPercent: 0,
        trendDeltaPercent: 0,
        totalElapsedMs: 0,
        streakDays: 0,
        tierCounts: tierCounts,
      );
    }

    var fullCount = 0;
    var partACount = 0;
    var partBCount = 0;
    var partCCount = 0;
    var bestPct = 0.0;
    var bestFull20 = 0.0;
    var totalElapsed = 0;

    double sumA = 0;
    int cntA = 0;
    double sumB = 0;
    int cntB = 0;
    double sumC = 0;
    int cntC = 0;

    final dayKeys = <String>{};
    for (final e in entries) {
      totalElapsed += e.elapsedMs;
      tierCounts[e.tier] = (tierCounts[e.tier] ?? 0) + 1;
      if (e.percent > bestPct) bestPct = e.percent;
      final d = e.createdAt.toLocal();
      dayKeys.add('${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}');

      switch (e.section) {
        case ExamSection.full:
          fullCount++;
          if (e.score20 > bestFull20) bestFull20 = e.score20;
          sumA += (e.partA / 20.0).clamp(0.0, 1.0);
          cntA++;
          sumB += (e.partB / 16.0).clamp(0.0, 1.0);
          cntB++;
          sumC += (e.partC / 24.0).clamp(0.0, 1.0);
          cntC++;
        case ExamSection.partA:
          partACount++;
          sumA += (e.partA / 20.0).clamp(0.0, 1.0);
          cntA++;
        case ExamSection.partB:
          partBCount++;
          sumB += (e.partB / 16.0).clamp(0.0, 1.0);
          cntB++;
        case ExamSection.partC:
          partCCount++;
          sumC += (e.partC / 24.0).clamp(0.0, 1.0);
          cntC++;
      }
    }

    final sorted = List<ExamHistoryEntry>.from(entries)
      ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
    final recentSlice = sorted.take(5).toList();
    final recentAvg = recentSlice.fold<double>(0, (s, e) => s + e.percent) /
        recentSlice.length;
    double trendDelta = 0;
    if (sorted.length >= 6) {
      final prevSlice = sorted.skip(5).take(5).toList();
      final prevAvg = prevSlice.fold<double>(0, (s, e) => s + e.percent) /
          prevSlice.length;
      trendDelta = recentAvg - prevAvg;
    } else if (sorted.length >= 2) {
      trendDelta = sorted.first.percent - sorted.last.percent;
    }

    // Calculate consecutive practice streak up to today/yesterday
    int streak = 0;
    var cursor = DateTime.now();
    String keyOf(DateTime dt) =>
        '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
    if (!dayKeys.contains(keyOf(cursor))) {
      cursor = cursor.subtract(const Duration(days: 1));
    }
    while (dayKeys.contains(keyOf(cursor))) {
      streak++;
      cursor = cursor.subtract(const Duration(days: 1));
    }

    final avgA = cntA > 0 ? sumA / cntA : null;
    final avgB = cntB > 0 ? sumB / cntB : null;
    final avgC = cntC > 0 ? sumC / cntC : null;

    ExamSection? weakest;
    double weakestVal = 2.0;
    for (final item in <(ExamSection, double?)>[
      (ExamSection.partA, avgA),
      (ExamSection.partB, avgB),
      (ExamSection.partC, avgC),
    ]) {
      final v = item.$2;
      if (v != null && v < weakestVal) {
        weakestVal = v;
        weakest = item.$1;
      }
    }

    return HistorySummaryStats(
      totalCount: entries.length,
      fullCount: fullCount,
      partACount: partACount,
      partBCount: partBCount,
      partCCount: partCCount,
      bestPercent: bestPct,
      bestFullScore20: bestFull20,
      recentAvgPercent: recentAvg,
      trendDeltaPercent: trendDelta,
      totalElapsedMs: totalElapsed,
      streakDays: streak,
      avgPartARatio: avgA,
      avgPartBRatio: avgB,
      avgPartCRatio: avgC,
      weakestSection: weakest,
      tierCounts: tierCounts,
    );
  }
}

/// Manages local (SharedPreferences, user-isolated) + cloud exam history sync.
class ExamHistoryStore extends ChangeNotifier {
  static const String _prefsPrefix = 'oc_exam_history_v1_';

  AuthController? _auth;
  String _boundUserId = 'local';
  List<ExamHistoryEntry> _entries = const [];
  bool _syncing = false;
  bool _loaded = false;
  String? _lastError;
  bool _disposed = false;

  ExamHistoryStore({AuthController? authController}) : _auth = authController;

  List<ExamHistoryEntry> get entries => _entries;
  List<ExamHistoryEntry> get activeEntries =>
      _entries.where((e) => !e.archived).toList();
  List<ExamHistoryEntry> get archivedEntries =>
      _entries.where((e) => e.archived).toList();
  bool get syncing => _syncing;
  bool get loaded => _loaded;
  String? get lastError => _lastError;
  String get boundUserId => _boundUserId;

  HistorySummaryStats get summary => HistorySummaryStats.compute(activeEntries);

  String get _storageKey => '$_prefsPrefix$_boundUserId';

  void attachAuth(AuthController? auth) {
    _auth = auth;
  }

  void _safeNotify() {
    if (!_disposed) notifyListeners();
  }

  List<ExamHistoryEntry> filteredBy(
    ExamSection? filter, {
    bool archived = false,
  }) {
    final base = archived ? archivedEntries : activeEntries;
    if (filter == null) return base;
    return base.where((e) => e.section == filter).toList();
  }

  void clearInMemory() {
    _boundUserId = 'local';
    _entries = const [];
    _loaded = false;
    _lastError = null;
    _safeNotify();
  }

  Future<void> bindUser(String userId, {bool syncRemote = true}) async {
    final normalized = userId.trim().isEmpty ? 'local' : userId.trim();
    if (_boundUserId == normalized && _loaded) {
      if (syncRemote && _auth?.isAuthenticated == true) {
        await syncFromServer();
      }
      return;
    }
    _boundUserId = normalized;
    _entries = const [];
    _loaded = false;
    _lastError = null;
    _safeNotify();
    await _loadLocal();
    if (syncRemote && _auth?.isAuthenticated == true) {
      await syncFromServer();
    }
  }

  Future<void> _loadLocal() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_storageKey);
      if (raw != null && raw.isNotEmpty) {
        final decoded = jsonDecode(raw);
        if (decoded is List) {
          final parsed = decoded
              .whereType<Map>()
              .map((m) => ExamHistoryEntry.fromServerJson(Map<String, dynamic>.from(m)))
              .toList()
            ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
          _entries = parsed;
          if (parsed.isNotEmpty) {
            await GlyphGuard.ensure(
              parsed.map((e) => e.paperTitle).join(' '),
            );
          }
        }
      }
    } catch (_) {}
    _loaded = true;
    _safeNotify();
  }

  Future<void> _persistLocal() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final encoded = jsonEncode(_entries.map((e) => e.toLocalJson()).toList());
      await prefs.setString(_storageKey, encoded);
    } catch (_) {}
  }

  Future<void> syncFromServer() async {
    final auth = _auth;
    if (auth == null || !auth.isAuthenticated || _syncing) return;
    _syncing = true;
    _lastError = null;
    _safeNotify();
    try {
      final bundle = await auth.fetchExamHistoryBundle(limit: 200);
      final deletedSet = bundle.deletedIds.toSet();
      final remoteEntries = bundle.records
          .map(ExamHistoryEntry.fromServerJson)
          .where((r) => r.id.isNotEmpty && !deletedSet.contains(r.id))
          .toList();

      final merged = <String, ExamHistoryEntry>{};
      for (final r in remoteEntries) {
        merged[r.id] = r.copyWith(synced: true);
      }

      final unsyncedLocal = <ExamHistoryEntry>[];
      for (final l in _entries) {
        if (l.id.isEmpty || deletedSet.contains(l.id)) continue;
        if (!l.synced) {
          merged[l.id] = l;
          unsyncedLocal.add(l);
        } else if (!merged.containsKey(l.id)) {
          // Server-deleted record should stay deleted across devices.
          continue;
        }
      }

      _entries = merged.values.toList()
        ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
      if (_entries.isNotEmpty) {
        await GlyphGuard.ensure(
          _entries.map((e) => e.paperTitle).join(' '),
        );
      }
      await _persistLocal();

      // Backfill all unsynced local records (no 20-item truncation).
      for (final item in unsyncedLocal) {
        final ok = await auth.saveExamHistoryPayload(item.toServerPayload());
        if (ok) {
          final idx = _entries.indexWhere((e) => e.id == item.id);
          if (idx != -1) {
            final next = List<ExamHistoryEntry>.from(_entries);
            next[idx] = next[idx].copyWith(synced: true);
            _entries = next;
          }
        }
      }
      await _persistLocal();
    } catch (e) {
      _lastError = '同步云端记录失败，已显示本地缓存';
    } finally {
      _syncing = false;
      _safeNotify();
    }
  }

  Future<void> recordExam(
    ExamRecord record, {
    bool updateExistingForPaper = false,
  }) async {
    final baseEntry = ExamHistoryEntry.fromExamRecord(record, synced: false);
    var existingIdx = _entries.indexWhere((e) => e.id == baseEntry.id);
    if (existingIdx == -1 && updateExistingForPaper) {
      existingIdx = _entries.indexWhere(
        (e) =>
            !e.archived &&
            e.paperId == baseEntry.paperId &&
            e.section == baseEntry.section,
      );
    }
    final entry = existingIdx != -1
        ? baseEntry.copyWith(
            id: _entries[existingIdx].id,
            attemptScores: <double>[
              ..._entries[existingIdx].attemptScores,
              _entries[existingIdx].effectiveScore,
            ],
          )
        : baseEntry;
    final next = List<ExamHistoryEntry>.from(_entries)
      ..removeWhere((e) => e.id == entry.id)
      ..insert(0, entry)
      ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
    _entries = next;
    _loaded = true;
    _safeNotify();
    await _persistLocal();

    final auth = _auth;
    if (auth != null && auth.isAuthenticated) {
      final ok = await auth.saveExamHistoryPayload(entry.toServerPayload());
      if (ok && !_disposed) {
        final idx = _entries.indexWhere((e) => e.id == entry.id);
        if (idx != -1) {
          final updated = List<ExamHistoryEntry>.from(_entries);
          updated[idx] = updated[idx].copyWith(synced: true);
          _entries = updated;
          await _persistLocal();
          _safeNotify();
        }
      }
    }
  }

  Future<void> setArchived(
    String id,
    bool archived, {
    bool syncRemote = true,
  }) async {
    final idx = _entries.indexWhere((e) => e.id == id);
    if (idx == -1) return;
    final updatedEntry = _entries[idx].copyWith(archived: archived, synced: false);
    final next = List<ExamHistoryEntry>.from(_entries);
    next[idx] = updatedEntry;
    _entries = next;
    _safeNotify();
    await _persistLocal();
    if (syncRemote) {
      await commitRemoteArchive(id, archived);
    }
  }

  Future<void> commitRemoteArchive(String id, bool archived) async {
    final idx = _entries.indexWhere((e) => e.id == id);
    if (idx == -1) return;
    final entry = _entries[idx];
    if (entry.archived != archived) return;
    final auth = _auth;
    if (auth != null && auth.isAuthenticated) {
      final ok = await auth.saveExamHistoryPayload(entry.toServerPayload());
      if (ok && !_disposed) {
        final curIdx = _entries.indexWhere((e) => e.id == id);
        if (curIdx != -1) {
          final syncedList = List<ExamHistoryEntry>.from(_entries);
          syncedList[curIdx] = syncedList[curIdx].copyWith(synced: true);
          _entries = syncedList;
          await _persistLocal();
          _safeNotify();
        }
      }
    }
  }

  Future<void> restoreEntry(
    ExamHistoryEntry entry, {
    bool syncRemote = false,
  }) async {
    final next = List<ExamHistoryEntry>.from(_entries)
      ..removeWhere((e) => e.id == entry.id)
      ..add(entry)
      ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
    _entries = next;
    _loaded = true;
    _safeNotify();
    await _persistLocal();
    if (syncRemote) {
      final auth = _auth;
      if (auth != null && auth.isAuthenticated) {
        unawaited(auth.saveExamHistoryPayload(entry.toServerPayload()));
      }
    }
  }

  Future<void> deleteEntry(String id, {bool syncRemote = true}) async {
    final next = _entries.where((e) => e.id != id).toList();
    _entries = next;
    _safeNotify();
    await _persistLocal();
    if (syncRemote) {
      await commitRemoteDelete(id);
    }
  }

  Future<void> commitRemoteDelete(String id) async {
    final auth = _auth;
    if (auth != null && auth.isAuthenticated) {
      unawaited(auth.deleteExamHistory(id));
    }
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
