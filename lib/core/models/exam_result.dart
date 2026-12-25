import 'dart:typed_data';

import '../audio/dual_track_recorder.dart';

class WordEvalResult {
  final String word;
  final double score; // 0..100
  final int dpMessage; // 0=normal, 16=miss, 32=add, 64=repeat
  final int begPosFrames; // 1 frame = 10ms
  final int endPosFrames;
  final String ipaHint;
  final String phonemeNote;

  const WordEvalResult({
    required this.word,
    required this.score,
    this.dpMessage = 0,
    this.begPosFrames = 0,
    this.endPosFrames = 0,
    this.ipaHint = '',
    this.phonemeNote = '',
  });

  bool get isMissed => dpMessage == 16;
  bool get isAdded => dpMessage == 32;
  bool get isRepeated => dpMessage == 64;
  bool get isExcellent => !isMissed && score >= 85;
  bool get isWarning => !isMissed && score >= 60 && score < 85;
  bool get isBad => !isMissed && score < 60;
}

class PartAResult {
  final double score20;
  final double accuracy;
  final double fluency;
  final double integrity;
  final bool isRejected;
  final int exceptInfo;
  final String statusNote;
  final bool isDemoScore;
  final bool hasError;
  final List<WordEvalResult> words;
  final Uint8List? recordingWav;

  const PartAResult({
    required this.score20,
    required this.accuracy,
    required this.fluency,
    required this.integrity,
    this.isRejected = false,
    this.exceptInfo = 0,
    this.statusNote = '',
    this.isDemoScore = false,
    this.hasError = false,
    this.words = const [],
    this.recordingWav,
  });
}

class OpenQuestionResult {
  final String label;
  final String prompt;
  final String transcript;
  final double score;
  final double fullScore;
  final List<String> keyPointsHit;
  final List<String> keyPointsMissed;
  final String feedback;
  final String referenceAnswer;
  final bool isDemoScore;
  final bool hasError;
  final Uint8List? recordingWav;

  const OpenQuestionResult({
    required this.label,
    required this.prompt,
    required this.transcript,
    required this.score,
    required this.fullScore,
    this.keyPointsHit = const [],
    this.keyPointsMissed = const [],
    this.feedback = '',
    this.referenceAnswer = '',
    this.isDemoScore = false,
    this.hasError = false,
    this.recordingWav,
  });
}

/// Captures a single open-ended question's metadata and locally buffered audio
/// so all grading happens AFTER the entire exam finishes (zero mid-exam interruptions).
class RecordedOpenItem {
  final String label;
  final String taskType;
  final String prompt;
  final List<String> keyPoints;
  final double fullScore;
  final String referenceAnswer;
  final RecordedAudio audio;

  const RecordedOpenItem({
    required this.label,
    required this.taskType,
    required this.prompt,
    required this.keyPoints,
    required this.fullScore,
    required this.referenceAnswer,
    required this.audio,
  });
}

/// Holds ALL recorded audios from one complete CELST sitting for batch upload & per-item retry.
class ExamRecordingBundle {
  final RecordedAudio partAAudio;
  final List<RecordedOpenItem> partBItems;
  final RecordedOpenItem partCItem;

  const ExamRecordingBundle({
    required this.partAAudio,
    required this.partBItems,
    required this.partCItem,
  });

  int get totalItems => 1 + partBItems.length + 1;
}

class ExamRecord {
  final String id;
  final String userId; // Reserved for phase-2 cloud account sync
  final bool synced; // Reserved for phase-2 cloud account sync
  final String paperId;
  final String paperTitle;
  final String candidateNo;
  final DateTime finishedAt;
  final int elapsedMs;
  final PartAResult partA;
  final List<OpenQuestionResult> partBQuestions; // 3 ask + 5 answer = 8 items
  final OpenQuestionResult partC;
  final ExamRecordingBundle? recordingBundle;

  const ExamRecord({
    required this.id,
    this.userId = 'local',
    this.synced = false,
    required this.paperId,
    required this.paperTitle,
    required this.candidateNo,
    required this.finishedAt,
    this.elapsedMs = 0,
    required this.partA,
    required this.partBQuestions,
    required this.partC,
    this.recordingBundle,
  });

  ExamRecord copyWith({
    PartAResult? partA,
    List<OpenQuestionResult>? partBQuestions,
    OpenQuestionResult? partC,
  }) {
    return ExamRecord(
      id: id,
      userId: userId,
      synced: synced,
      paperId: paperId,
      paperTitle: paperTitle,
      candidateNo: candidateNo,
      finishedAt: finishedAt,
      elapsedMs: elapsedMs,
      partA: partA ?? this.partA,
      partBQuestions: partBQuestions ?? this.partBQuestions,
      partC: partC ?? this.partC,
      recordingBundle: recordingBundle,
    );
  }

  double get partBScore16 {
    final sum = partBQuestions.fold<double>(0, (a, b) => a + b.score);
    return sum.clamp(0, 16);
  }

  double get rawTotal60 =>
      (partA.score20 + partBScore16 + partC.score).clamp(0, 60);

  /// Guangdong CELST official conversion: round(rawTotal60 / 3)
  int get gaokaoScore20 => computeGaokaoScore20(rawTotal60);

  static int computeGaokaoScore20(double rawTotal60) {
    return (rawTotal60 / 3.0).round().clamp(0, 20);
  }

  bool get hasDemoScore =>
      partA.isDemoScore ||
      partC.isDemoScore ||
      partBQuestions.any((q) => q.isDemoScore);
}
