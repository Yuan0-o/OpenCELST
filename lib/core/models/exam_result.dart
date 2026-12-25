import 'dart:typed_data';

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
    this.recordingWav,
  });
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
  });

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
