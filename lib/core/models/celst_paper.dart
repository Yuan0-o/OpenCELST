import 'dart:typed_data';

import 'video_source.dart';

export 'video_source.dart';

class CelstFlowConfig {
  final int partAPrepSec;
  final int partAListenAgainCountdownSec;
  final int partARecordCountdownSec;
  final int partBScenarioReadSec;
  final int partBCountdownSec;
  final int partBAskPrepSec;
  final int partBAskRecordSec;
  final int partBReplyPlayCount;
  final int partBReplyGapMs;
  final int partBAnsLeadPauseMs;
  final int partBAnsPlayCount;
  final int partBAnsGapMs;
  final int partBAnsPrepSec;
  final int partBAnsRecordSec;
  final int partCSynopsisReadSec;
  final int partCInterPlayGapSec;
  final int partCPrepSec;
  final int partCRetellCountdownSec;
  final int partCRecordSec;

  const CelstFlowConfig({
    this.partAPrepSec = 60,
    this.partAListenAgainCountdownSec = 5,
    this.partARecordCountdownSec = 5,
    this.partBScenarioReadSec = 30,
    this.partBCountdownSec = 3,
    this.partBAskPrepSec = 20,
    this.partBAskRecordSec = 10,
    this.partBReplyPlayCount = 2,
    this.partBReplyGapMs = 2000,
    this.partBAnsLeadPauseMs = 900,
    this.partBAnsPlayCount = 2,
    this.partBAnsGapMs = 2000,
    this.partBAnsPrepSec = 10,
    this.partBAnsRecordSec = 10,
    this.partCSynopsisReadSec = 15,
    this.partCInterPlayGapSec = 5,
    this.partCPrepSec = 60,
    this.partCRetellCountdownSec = 5,
    this.partCRecordSec = 120,
  });

  static int _readInt(
    Map<String, dynamic> j,
    String key,
    int fallback, {
    required int min,
    required int max,
  }) {
    final raw = j[key];
    if (raw is num && raw.isFinite) {
      return raw.toInt().clamp(min, max);
    }
    return fallback;
  }

  factory CelstFlowConfig.fromJson(Map<String, dynamic> j) => CelstFlowConfig(
        partAPrepSec: _readInt(j, 'partAPrepSec', 60, min: 5, max: 300),
        partAListenAgainCountdownSec:
            _readInt(j, 'partAListenAgainCountdownSec', 5, min: 0, max: 30),
        partARecordCountdownSec:
            _readInt(j, 'partARecordCountdownSec', 5, min: 0, max: 30),
        partBScenarioReadSec:
            _readInt(j, 'partBScenarioReadSec', 30, min: 5, max: 180),
        partBCountdownSec:
            _readInt(j, 'partBCountdownSec', 3, min: 0, max: 10),
        partBAskPrepSec: _readInt(j, 'partBAskPrepSec', 20, min: 5, max: 120),
        partBAskRecordSec:
            _readInt(j, 'partBAskRecordSec', 10, min: 3, max: 60),
        partBReplyPlayCount:
            _readInt(j, 'partBReplyPlayCount', 2, min: 1, max: 2),
        partBReplyGapMs:
            _readInt(j, 'partBReplyGapMs', 2000, min: 0, max: 15000),
        partBAnsLeadPauseMs:
            _readInt(j, 'partBAnsLeadPauseMs', 900, min: 0, max: 15000),
        partBAnsPlayCount:
            _readInt(j, 'partBAnsPlayCount', 2, min: 1, max: 2),
        partBAnsGapMs:
            _readInt(j, 'partBAnsGapMs', 2000, min: 0, max: 15000),
        partBAnsPrepSec: _readInt(j, 'partBAnsPrepSec', 10, min: 3, max: 120),
        partBAnsRecordSec:
            _readInt(j, 'partBAnsRecordSec', 10, min: 3, max: 60),
        partCSynopsisReadSec:
            _readInt(j, 'partCSynopsisReadSec', 15, min: 5, max: 120),
        partCInterPlayGapSec:
            _readInt(j, 'partCInterPlayGapSec', 5, min: 0, max: 30),
        partCPrepSec: _readInt(j, 'partCPrepSec', 60, min: 5, max: 300),
        partCRetellCountdownSec:
            _readInt(j, 'partCRetellCountdownSec', 5, min: 0, max: 30),
        partCRecordSec: _readInt(j, 'partCRecordSec', 120, min: 15, max: 300),
      );

  Map<String, dynamic> toJson() => {
        'partAPrepSec': partAPrepSec,
        'partAListenAgainCountdownSec': partAListenAgainCountdownSec,
        'partARecordCountdownSec': partARecordCountdownSec,
        'partBScenarioReadSec': partBScenarioReadSec,
        'partBCountdownSec': partBCountdownSec,
        'partBAskPrepSec': partBAskPrepSec,
        'partBAskRecordSec': partBAskRecordSec,
        'partBReplyPlayCount': partBReplyPlayCount,
        'partBReplyGapMs': partBReplyGapMs,
        'partBAnsLeadPauseMs': partBAnsLeadPauseMs,
        'partBAnsPlayCount': partBAnsPlayCount,
        'partBAnsGapMs': partBAnsGapMs,
        'partBAnsPrepSec': partBAnsPrepSec,
        'partBAnsRecordSec': partBAnsRecordSec,
        'partCSynopsisReadSec': partCSynopsisReadSec,
        'partCInterPlayGapSec': partCInterPlayGapSec,
        'partCPrepSec': partCPrepSec,
        'partCRetellCountdownSec': partCRetellCountdownSec,
        'partCRecordSec': partCRecordSec,
      };
}

class CelstPaper {
  final String section;
  final String id;
  final String title;
  final String? description;
  final String? sourceType;
  final String? sourceLabel;
  final CelstFlowConfig flow;
  final Map<String, String> prompts;
  final PartAData partA;
  final PartBData partB;
  final PartCData partC;

  /// Extracted in-memory audio & video files keyed by relative path inside .zip
  /// e.g. "media/partA/audio.mp3" -> Uint8List
  final Map<String, Uint8List> audioAssets;

  const CelstPaper({
    this.section = 'full',
    required this.id,
    required this.title,
    this.description,
    this.sourceType,
    this.sourceLabel,
    this.flow = const CelstFlowConfig(),
    this.prompts = const {},
    required this.partA,
    required this.partB,
    required this.partC,
    this.audioAssets = const {},
  });

  CelstPaper copyWith({
    String? id,
    String? title,
    String? description,
    String? sourceType,
    String? sourceLabel,
  }) =>
      CelstPaper(
        section: section,
        id: id ?? this.id,
        title: title ?? this.title,
        description: description ?? this.description,
        sourceType: sourceType ?? this.sourceType,
        sourceLabel: sourceLabel ?? this.sourceLabel,
        flow: flow,
        prompts: prompts,
        partA: partA,
        partB: partB,
        partC: partC,
        audioAssets: audioAssets,
      );

  Uint8List? get partAVideoBytes {
    final key = partA.videoAsset;
    if (key != null && key.isNotEmpty && audioAssets[key]?.isNotEmpty == true) {
      return audioAssets[key];
    }
    final standard = audioAssets['media/partA/video.mp4'];
    return (standard != null && standard.isNotEmpty) ? standard : null;
  }

  /// Resolves how many times a Part B three-question computer reply should be played.
  /// Legacy unsplit remote `partB.m4a` segments (>= 42s) already include both plays + pause.
  int effectiveReplyPlayCount(RolePlayAskItem item) {
    if (item.replyPlayCount != null) {
      return item.replyPlayCount!.clamp(1, 2);
    }
    if (audioAssets[item.computerReplyAudio]?.isNotEmpty == true) {
      return flow.partBReplyPlayCount.clamp(1, 2);
    }
    if (partB.audioUrls.isNotEmpty &&
        item.replyStartSec != null &&
        item.replyEndSec != null &&
        (item.replyEndSec! - item.replyStartSec!) >= 42.0) {
      return 1;
    }
    return flow.partBReplyPlayCount.clamp(1, 2);
  }

  /// Resolves the pause in ms between repeated plays of a Part B reply clip (2s official spec).
  int effectiveReplyGapMs(RolePlayAskItem item) {
    final raw = item.replyGapMs ?? flow.partBReplyGapMs;
    if (raw <= 0 || raw == 2700 || raw == 5000) {
      return 2000;
    }
    return raw.clamp(500, 15000);
  }

  /// Resolves the silent buffer pause in ms before a Part B five-answer question begins (0.9s spec).
  int effectiveAnsLeadPauseMs() {
    final raw = flow.partBAnsLeadPauseMs;
    if (raw <= 0 || raw == 2700) {
      return 900;
    }
    return raw.clamp(300, 10000);
  }

  /// Whether a Part B five-answer audio segment already contains the spoken lead-in
  /// ("Please get ready to answer the X question.").
  bool effectiveQuestionIncludesLeadIn(RolePlayAnswerItem item) {
    if (item.includesLeadIn != null) {
      return item.includesLeadIn!;
    }
    if (audioAssets[item.questionAudio]?.isNotEmpty == true) {
      return false;
    }
    if (partB.audioUrls.isNotEmpty &&
        item.questionStartSec != null &&
        item.questionEndSec != null) {
      if (item.questionPlayCount == 2) {
        return false;
      }
      return (item.questionEndSec! - item.questionStartSec!) >= 9.0;
    }
    return false;
  }

  /// Resolves how many times a Part B five-answer question should be played (default 2).
  int effectiveQuestionPlayCount(RolePlayAnswerItem item) {
    if (audioAssets[item.questionAudio]?.isNotEmpty == true) {
      return 2;
    }
    if (item.questionPlayCount != null) {
      return item.questionPlayCount!.clamp(1, 2);
    }
    if (partB.audioUrls.isNotEmpty &&
        item.questionStartSec != null &&
        item.questionEndSec != null &&
        (item.questionEndSec! - item.questionStartSec!) >= 9.0) {
      return 1;
    }
    return flow.partBAnsPlayCount <= 1 ? 2 : flow.partBAnsPlayCount.clamp(1, 2);
  }

  /// Resolves the pause in ms between repeated plays of a Part B five-answer question (2s official spec).
  int effectiveQuestionGapMs(RolePlayAnswerItem item) {
    final raw = item.questionGapMs ?? flow.partBAnsGapMs;
    if (raw <= 0 || raw == 2700 || raw == 5000) {
      return 2000;
    }
    return raw.clamp(500, 15000);
  }

  /// Unified Part A video source descriptor (supports explicit `videoSource`,
  /// legacy Bilibili `sourceBvid` + `videoTimeline`, or direct `videoUrl`).
  PartAVideoSource? get effectivePartAVideoSource {
    if (partA.videoSource != null) return partA.videoSource;
    final bvid = partA.sourceBvid?.trim() ?? '';
    if (bvid.isNotEmpty) {
      final tl = partA.videoTimeline;
      final window = tl != null
          ? VideoSegmentWindow(
              listenStartMs: (tl.listenStartSec * 1000).round(),
              listenEndMs: (tl.listenEndSec * 1000).round(),
              recordStartMs: (tl.recStartSec * 1000).round(),
              recordEndMs: (tl.recEndSec * 1000).round(),
            )
          : null;
      final fallbackUrl = partA.videoUrl?.trim();
      return PartAVideoSource(
        provider: VideoProvider.bilibili,
        mode: VideoPlaybackMode.singleStream,
        hasAudioTrack: true,
        bvid: bvid,
        cid: partA.sourceCid,
        page: partA.sourcePage ?? 1,
        url: (fallbackUrl != null && fallbackUrl.isNotEmpty) ? fallbackUrl : null,
        cacheKey: 'bili_${bvid}_${partA.sourceCid ?? partA.sourcePage ?? 1}',
        window: window,
      );
    }
    final legacyUrl = partA.videoUrl?.trim() ?? '';
    if (legacyUrl.isNotEmpty) {
      return PartAVideoSource.directUrl(url: legacyUrl);
    }
    return null;
  }

  bool get hasPartAVideo =>
      partAVideoBytes != null ||
      partA.videoSource != null ||
      (partA.sourceBvid?.trim().isNotEmpty ?? false) ||
      (partA.videoUrl?.trim().isNotEmpty ?? false);

  bool get hasPartASubtitleTimeline => partA.subtitles.isNotEmpty;

  /// Effective Part A listen segment start (seconds), checking `videoTimeline`
  /// first and falling back to `videoSource.window`.
  double? get effectivePartAListenStartSec {
    final tl = partA.videoTimeline;
    if (tl != null && tl.listenEndSec > tl.listenStartSec) {
      return tl.listenStartSec;
    }
    final w = effectivePartAVideoSource?.window;
    if (w != null && w.listenEndMs > w.listenStartMs) {
      return w.listenStartMs / 1000.0;
    }
    return null;
  }

  /// Effective Part A listen segment end (seconds).
  double? get effectivePartAListenEndSec {
    final tl = partA.videoTimeline;
    if (tl != null && tl.listenEndSec > tl.listenStartSec) {
      return tl.listenEndSec;
    }
    final w = effectivePartAVideoSource?.window;
    if (w != null && w.listenEndMs > w.listenStartMs) {
      return w.listenEndMs / 1000.0;
    }
    return null;
  }

  /// Effective Part A shadowing/record segment start (seconds).
  double? get effectivePartARecordStartSec {
    final tl = partA.videoTimeline;
    if (tl != null && tl.recEndSec > tl.recStartSec) {
      return tl.recStartSec;
    }
    final w = effectivePartAVideoSource?.window;
    if (w != null && w.recordEndMs > w.recordStartMs) {
      return w.recordStartMs / 1000.0;
    }
    return null;
  }

  /// Effective Part A shadowing/record segment end (seconds).
  double? get effectivePartARecordEndSec {
    final tl = partA.videoTimeline;
    if (tl != null && tl.recEndSec > tl.recStartSec) {
      return tl.recEndSec;
    }
    final w = effectivePartAVideoSource?.window;
    if (w != null && w.recordEndMs > w.recordStartMs) {
      return w.recordEndMs / 1000.0;
    }
    return null;
  }

  /// Resolved Part A original-audio playback duration in seconds (~60s, scaled
  /// to the actual video segment / duration / subtitle end when known).
  int get resolvedPartAListenSec {
    final s = effectivePartAListenStartSec;
    final e = effectivePartAListenEndSec;
    if (s != null && e != null && e > s) {
      return (e - s).ceil().clamp(15, 180);
    }
    final durSec = partA.durationSec;
    if (durSec != null && durSec >= 10) {
      return durSec.clamp(15, 180);
    }
    final durMs = partA.videoSource?.durationMs;
    if (durMs != null && durMs >= 10000) {
      return (durMs / 1000.0).ceil().clamp(15, 180);
    }
    if (partA.subtitles.isNotEmpty && partA.subtitles.last.endMs >= 10000) {
      return (partA.subtitles.last.endMs / 1000.0).ceil().clamp(15, 180);
    }
    if (partA.recordSec >= 20) {
      return partA.recordSec.clamp(20, 180);
    }
    return 60;
  }

  /// Resolved Part A shadowing/recording duration in seconds (~60s, scaled to
  /// the actual video segment / duration / subtitle end when known).
  int get resolvedPartARecordSec {
    final s = effectivePartARecordStartSec;
    final e = effectivePartARecordEndSec;
    if (s != null && e != null && e > s) {
      return (e - s).ceil().clamp(15, 180);
    }
    final durSec = partA.durationSec;
    if (durSec != null && durSec >= 10) {
      return durSec.clamp(15, 180);
    }
    final durMs = partA.videoSource?.durationMs;
    if (durMs != null && durMs >= 10000) {
      return (durMs / 1000.0).ceil().clamp(15, 180);
    }
    if (partA.subtitles.isNotEmpty && partA.subtitles.last.endMs >= 10000) {
      return (partA.subtitles.last.endMs / 1000.0).ceil().clamp(15, 180);
    }
    if (partA.recordSec >= 20) {
      return partA.recordSec.clamp(20, 180);
    }
    return 60;
  }

  factory CelstPaper.fromJson(
    Map<String, dynamic> json, {
    Map<String, Uint8List> audioAssets = const {},
  }) {
    final rawPrompts = json['prompts'];
    final promptsMap = <String, String>{};
    if (rawPrompts is Map) {
      rawPrompts.forEach((k, v) {
        final key = k.toString().trim();
        final val = v?.toString().trim() ?? '';
        if (key.isNotEmpty && val.isNotEmpty) {
          promptsMap[key] = val;
        }
      });
    }
    final rawFlow = json['flow'];
    final flowConfig = rawFlow is Map<String, dynamic>
        ? CelstFlowConfig.fromJson(rawFlow)
        : const CelstFlowConfig();
    final rawSection = (json['section'] as String?)?.trim().toLowerCase() ?? 'full';
    final section = const {'full', 'part_a', 'part_b', 'part_c'}.contains(rawSection)
        ? rawSection
        : 'full';
    final rawPartA = json['partA'];
    final rawPartB = json['partB'];
    final rawPartC = json['partC'];
    return CelstPaper(
      section: section,
      id: json['id'] as String? ?? 'custom-paper',
      title: json['title'] as String? ?? '未命名模拟卷',
      description: json['description'] as String?,
      flow: flowConfig,
      prompts: promptsMap,
      partA: rawPartA is Map<String, dynamic>
          ? PartAData.fromJson(rawPartA)
          : const PartAData(title: 'Part A', modelAudio: '', text: ''),
      partB: rawPartB is Map<String, dynamic>
          ? PartBData.fromJson(rawPartB)
          : const PartBData(
              title: 'Part B',
              scenarioZh: '',
              dialogueAudio: '',
              threeQuestions: [],
              fiveAnswers: [],
            ),
      partC: rawPartC is Map<String, dynamic>
          ? PartCData.fromJson(rawPartC)
          : const PartCData(
              title: 'Part C',
              storyHintZh: '',
              keywords: [],
              storyAudio: '',
              keyPoints: [],
            ),
      audioAssets: audioAssets,
    );
  }

  Map<String, dynamic> toJson() => {
        if (section != 'full') 'section': section,
        'id': id,
        'title': title,
        if (description != null) 'description': description,
        'flow': flow.toJson(),
        if (prompts.isNotEmpty) 'prompts': prompts,
        'partA': partA.toJson(),
        'partB': partB.toJson(),
        'partC': partC.toJson(),
      };
}

class SubtitleCue {
  final int startMs;
  final int endMs;
  final String text;

  const SubtitleCue({
    required this.startMs,
    required this.endMs,
    required this.text,
  });

  factory SubtitleCue.fromJson(Map<String, dynamic> j) => SubtitleCue(
        startMs: (j['startMs'] as num?)?.toInt() ?? 0,
        endMs: (j['endMs'] as num?)?.toInt() ?? 0,
        text: j['text'] as String? ?? '',
      );

  Map<String, dynamic> toJson() => {
        'startMs': startMs,
        'endMs': endMs,
        'text': text,
      };

  static String? activeTextAt(List<SubtitleCue> cues, int positionMs) {
    for (final cue in cues) {
      if (positionMs >= cue.startMs && positionMs <= cue.endMs) {
        return cue.text;
      }
    }
    return null;
  }

  static const int defaultMaxChars = 76;
  static const int _minChunkChars = 18;
  static const String _dotPlaceholder = '\u0000';
  static final RegExp _decimalRe = RegExp(r'(?<=\d)\.(?=\d)');
  static final RegExp _abbrevMultiRe = RegExp(
    r'\b(?:e\.g|i\.e|U\.S|U\.K)\.',
    caseSensitive: false,
  );
  static final RegExp _abbrevTimeRe = RegExp(
    r'\b(a\.m|p\.m|etc)\.(?!\s+[A-Z])',
    caseSensitive: false,
  );
  static final RegExp _abbrevTimeInternalRe = RegExp(
    r'\b(a|p)\.(m)\.',
    caseSensitive: false,
  );
  static final RegExp _abbrevSingleRe = RegExp(
    r'\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs)\.',
    caseSensitive: false,
  );
  static final RegExp _sentenceSplitRe = RegExp(
    r'(?<=[.!?])(?:["”' "'" r'’)\]]*)(?=\s+|$)',
  );
  static final RegExp _p1SplitRe = RegExp(r'(?:[;:—]|\s-\s)\s*');
  static final RegExp _p2SplitRe = RegExp(r',\s+');
  static final RegExp _clauseWordRe = RegExp(
    r'\s+(?=(?:and|but|or|so|while|when|where|which|that|because|although|though|since|before|after|until|as|with|for|making|allowing|creating|bringing|showing|turning|leaving|helping)\b)',
    caseSensitive: false,
  );
  static final RegExp _spaceRe = RegExp(r'\s+');

  static List<String> _splitSentences(String text) {
    final cleaned = text.replaceAll(_spaceRe, ' ').trim();
    if (cleaned.isEmpty) return const [];
    var protected = cleaned.replaceAll(_decimalRe, _dotPlaceholder);
    protected = protected.replaceAllMapped(
      _abbrevMultiRe,
      (m) => m.group(0)!.replaceAll('.', _dotPlaceholder),
    );
    protected = protected.replaceAllMapped(
      _abbrevTimeRe,
      (m) => m.group(0)!.replaceAll('.', _dotPlaceholder),
    );
    protected = protected.replaceAllMapped(
      _abbrevTimeInternalRe,
      (m) => '${m.group(1)}$_dotPlaceholder${m.group(2)}.',
    );
    protected = protected.replaceAllMapped(
      _abbrevSingleRe,
      (m) => '${m.group(1)}$_dotPlaceholder',
    );
    final raw = protected
        .split(_sentenceSplitRe)
        .map((s) => s.replaceAll(_dotPlaceholder, '.').trim())
        .where((s) => s.isNotEmpty)
        .toList();
    return raw.isEmpty ? [cleaned] : raw;
  }

  static int _pickSplitIndex(String s, int maxChars, double target) {
    final length = s.length;
    final minChunk = _minChunkChars < (length ~/ 4)
        ? _minChunkChars
        : ((length ~/ 4) < 8 ? 8 : (length ~/ 4));
    var lo = minChunk > (length - maxChars) ? minChunk : (length - maxChars);
    var hi = maxChars < (length - minChunk) ? maxChars : (length - minChunk);
    if (hi < lo) {
      lo = 1;
      hi = maxChars < (length - 1) ? maxChars : (length - 1);
    }

    int? best(Iterable<int> positions) {
      int? chosen;
      var bestDist = double.infinity;
      for (final pos in positions) {
        if (pos < lo || pos > hi) continue;
        final d = (pos - target).abs();
        if (d < bestDist) {
          bestDist = d;
          chosen = pos;
        }
      }
      return chosen;
    }

    final p1 = _p1SplitRe
        .allMatches(s)
        .map((m) => m.end)
        .where((e) => e < length);
    final b1 = best(p1);
    if (b1 != null) return b1;

    final p2 = _p2SplitRe
        .allMatches(s)
        .map((m) => m.end)
        .where((e) => e < length);
    final b2 = best(p2);
    if (b2 != null) return b2;

    final p3 = _clauseWordRe
        .allMatches(s)
        .map((m) => m.end)
        .where((e) => e > 0 && e < length);
    final b3 = best(p3);
    if (b3 != null) return b3;

    final p4 = _spaceRe
        .allMatches(s)
        .map((m) => m.end)
        .where((e) => e > 0 && e < length);
    final b4 = best(p4);
    if (b4 != null) return b4;

    var lastSpace = -1;
    for (final m in _spaceRe.allMatches(s)) {
      if (m.end > 0 && m.end <= maxChars) {
        lastSpace = m.end;
      }
    }
    if (lastSpace > 0) return lastSpace;
    return maxChars < length ? maxChars : length;
  }

  static List<String> _splitSubtitleSegments(String sentence, int maxChars) {
    final cleaned = sentence.replaceAll(_spaceRe, ' ').trim();
    if (cleaned.isEmpty) return const [];
    final limit = maxChars < 20 ? 20 : maxChars;
    if (cleaned.length <= limit) return [cleaned];

    var pieces = (cleaned.length + limit - 1) ~/ limit;
    if (pieces < 2) pieces = 2;
    final out = <String>[];
    var remaining = cleaned;
    while (remaining.length > limit && pieces > 1) {
      final target = remaining.length / pieces;
      final splitAt = _pickSplitIndex(remaining, limit, target);
      final left = remaining.substring(0, splitAt).trim();
      final right = remaining.substring(splitAt).trim();
      if (left.isEmpty || right.isEmpty) break;
      out.add(left);
      remaining = right;
      pieces = (remaining.length + limit - 1) ~/ limit;
      if (pieces < 1) pieces = 1;
    }
    while (remaining.length > limit) {
      final splitAt = _pickSplitIndex(remaining, limit, limit * 0.85);
      final left = remaining.substring(0, splitAt).trim();
      final right = remaining.substring(splitAt).trim();
      if (left.isEmpty || right.isEmpty) {
        out.add(remaining.substring(0, limit).trim());
        remaining = remaining.substring(limit).trim();
        break;
      }
      out.add(left);
      remaining = right;
    }
    if (remaining.isNotEmpty) {
      out.add(remaining);
    }
    return out;
  }

  /// Normalizes cues so every displayed subtitle contains at most 1 sentence and <= [maxChars] chars.
  static List<SubtitleCue> normalizeForDisplay(
    List<SubtitleCue> cues, {
    int maxChars = defaultMaxChars,
  }) {
    if (cues.isEmpty) return const [];
    final out = <SubtitleCue>[];
    for (final cue in cues) {
      final raw = cue.text.replaceAll(_spaceRe, ' ').trim();
      if (raw.isEmpty) continue;
      final chunks = <String>[];
      for (final sent in _splitSentences(raw)) {
        chunks.addAll(_splitSubtitleSegments(sent, maxChars));
      }
      if (chunks.isEmpty) continue;
      if (chunks.length == 1 && chunks.first == cue.text.trim()) {
        out.add(cue);
        continue;
      }
      if (chunks.length == 1) {
        out.add(SubtitleCue(
          startMs: cue.startMs,
          endMs: cue.endMs,
          text: chunks.first,
        ));
        continue;
      }
      final minSpan = chunks.length * 250;
      final rawSpan = cue.endMs - cue.startMs;
      final spanMs = rawSpan > minSpan ? rawSpan : minSpan;
      final endMs = cue.startMs + spanMs;
      final weights = chunks.map((seg) {
        final commas = ','.allMatches(seg).length;
        final semis = ';'.allMatches(seg).length;
        final w = seg.length + 4.0 * commas + 5.0 * semis;
        return w > 1.0 ? w : 1.0;
      }).toList();
      final totalW = weights.fold<double>(0.0, (a, b) => a + b);
      var cursor = cue.startMs;
      for (var i = 0; i < chunks.length; i++) {
        final int nextMs;
        if (i == chunks.length - 1) {
          nextMs = endMs;
        } else {
          final rem = chunks.length - 1 - i;
          var dur = (spanMs * (weights[i] / (totalW > 0 ? totalW : chunks.length))).round();
          if (dur < 250) dur = 250;
          final cap = endMs - rem * 250;
          nextMs = (cursor + dur) < cap ? (cursor + dur) : cap;
        }
        out.add(SubtitleCue(
          startMs: cursor,
          endMs: nextMs,
          text: chunks[i],
        ));
        cursor = nextMs;
      }
    }
    return out;
  }
}

class PartAVideoTimeline {
  final double listenStartSec;
  final double listenEndSec;
  final double recStartSec;
  final double recEndSec;

  const PartAVideoTimeline({
    required this.listenStartSec,
    required this.listenEndSec,
    required this.recStartSec,
    required this.recEndSec,
  });

  factory PartAVideoTimeline.fromJson(Map<String, dynamic> j) =>
      PartAVideoTimeline(
        listenStartSec: (j['listenStartSec'] as num?)?.toDouble() ?? 0,
        listenEndSec: (j['listenEndSec'] as num?)?.toDouble() ?? 0,
        recStartSec: (j['recStartSec'] as num?)?.toDouble() ?? 0,
        recEndSec: (j['recEndSec'] as num?)?.toDouble() ?? 0,
      );

  Map<String, dynamic> toJson() => {
        'listenStartSec': listenStartSec,
        'listenEndSec': listenEndSec,
        'recStartSec': recStartSec,
        'recEndSec': recEndSec,
      };
}

class PartAData {
  final String title;
  final double fullScore;
  final String modelAudio;
  final String? videoAsset;
  final String? videoUrl;
  final String? sourceBvid;
  final int? sourceCid;
  final int? sourcePage;
  final String? sourceUrl;
  final PartAVideoTimeline? videoTimeline;
  final PartAVideoSource? videoSource;
  final bool burnedInSubtitles;
  final List<SubtitleCue> subtitles;
  final String text;
  final String? highlightSentence;
  final String? speakerHint;
  final int prepareSec;
  final int recordSec;
  final int? durationSec;

  const PartAData({
    required this.title,
    this.fullScore = 20,
    required this.modelAudio,
    this.videoAsset,
    this.videoUrl,
    this.sourceBvid,
    this.sourceCid,
    this.sourcePage,
    this.sourceUrl,
    this.videoTimeline,
    this.videoSource,
    this.burnedInSubtitles = false,
    this.subtitles = const [],
    required this.text,
    this.highlightSentence,
    this.speakerHint,
    this.prepareSec = 60,
    this.recordSec = 60,
    this.durationSec,
  });

  factory PartAData.fromJson(Map<String, dynamic> j) => PartAData(
        title: j['title'] as String? ?? 'Part A Reading Aloud',
        fullScore: (j['fullScore'] as num?)?.toDouble() ?? 20,
        modelAudio: j['modelAudio'] as String? ?? 'media/partA/audio.mp3',
        videoAsset: j['videoAsset'] as String?,
        videoUrl: j['videoUrl'] as String?,
        sourceBvid: j['sourceBvid'] as String?,
        sourceCid: (j['sourceCid'] as num?)?.toInt(),
        sourcePage: (j['sourcePage'] as num?)?.toInt(),
        sourceUrl: j['sourceUrl'] as String?,
        videoTimeline: j['videoTimeline'] is Map<String, dynamic>
            ? PartAVideoTimeline.fromJson(
                j['videoTimeline'] as Map<String, dynamic>,
              )
            : null,
        videoSource: j['videoSource'] is Map<String, dynamic>
            ? PartAVideoSource.fromJson(
                j['videoSource'] as Map<String, dynamic>,
              )
            : null,
        burnedInSubtitles: j['burnedInSubtitles'] as bool? ?? false,
        subtitles: (j['subtitles'] as List<dynamic>? ?? const [])
            .whereType<Map<String, dynamic>>()
            .map(SubtitleCue.fromJson)
            .toList(),
        text: j['text'] as String? ?? '',
        highlightSentence: j['highlightSentence'] as String?,
        speakerHint: j['speakerHint'] as String?,
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 60,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 60,
        durationSec: (j['durationSec'] as num?)?.toInt(),
      );

  Map<String, dynamic> toJson() => {
        'title': title,
        'fullScore': fullScore,
        'modelAudio': modelAudio,
        if (videoAsset != null) 'videoAsset': videoAsset,
        if (videoUrl != null) 'videoUrl': videoUrl,
        if (sourceBvid != null) 'sourceBvid': sourceBvid,
        if (sourceCid != null) 'sourceCid': sourceCid,
        if (sourcePage != null) 'sourcePage': sourcePage,
        if (sourceUrl != null) 'sourceUrl': sourceUrl,
        if (videoTimeline != null) 'videoTimeline': videoTimeline!.toJson(),
        if (videoSource != null) 'videoSource': videoSource!.toJson(),
        if (burnedInSubtitles) 'burnedInSubtitles': true,
        if (subtitles.isNotEmpty)
          'subtitles': subtitles.map((e) => e.toJson()).toList(),
        'text': text,
        if (highlightSentence != null) 'highlightSentence': highlightSentence,
        if (speakerHint != null) 'speakerHint': speakerHint,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        if (durationSec != null) 'durationSec': durationSec,
      };
}

class PartBData {
  final String title;
  final double fullScore;
  final String scenarioZh;
  final String vocabLabel;
  final List<String> vocabHints;
  final String dialogueAudio;
  final List<String> audioUrls;
  final int dialoguePlayCount;
  final double? dialogueStartSec;
  final double? dialogueEndSec;
  final String? dialogueTranscript;
  final List<RolePlayAskItem> threeQuestions;
  final List<RolePlayAnswerItem> fiveAnswers;

  const PartBData({
    required this.title,
    this.fullScore = 16,
    required this.scenarioZh,
    this.vocabLabel = '参考词汇',
    this.vocabHints = const [],
    required this.dialogueAudio,
    this.audioUrls = const [],
    this.dialoguePlayCount = 1,
    this.dialogueStartSec,
    this.dialogueEndSec,
    this.dialogueTranscript,
    required this.threeQuestions,
    required this.fiveAnswers,
  });

  factory PartBData.fromJson(Map<String, dynamic> j) => PartBData(
        title: j['title'] as String? ?? 'Part B Role Play',
        fullScore: (j['fullScore'] as num?)?.toDouble() ?? 16,
        scenarioZh: j['scenarioZh'] as String? ?? '',
        vocabLabel: (j['vocabLabel'] as String?)?.trim().isNotEmpty == true
            ? (j['vocabLabel'] as String).trim()
            : '参考词汇',
        vocabHints: (j['vocabHints'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        dialogueAudio: j['dialogueAudio'] as String? ?? 'media/partB/dialogue.mp3',
        audioUrls: (j['audioUrls'] as List<dynamic>?)
                ?.map((e) => e.toString().trim())
                .where((s) => s.isNotEmpty)
                .toList() ??
            const [],
        dialoguePlayCount: (j['dialoguePlayCount'] as num?)?.toInt() ?? 1,
        dialogueStartSec: (j['dialogueStartSec'] as num?)?.toDouble(),
        dialogueEndSec: (j['dialogueEndSec'] as num?)?.toDouble(),
        dialogueTranscript: j['dialogueTranscript'] as String?,
        threeQuestions: (j['threeQuestions'] as List<dynamic>? ?? [])
            .map((e) => RolePlayAskItem.fromJson(e as Map<String, dynamic>))
            .toList(),
        fiveAnswers: (j['fiveAnswers'] as List<dynamic>? ?? [])
            .map((e) => RolePlayAnswerItem.fromJson(e as Map<String, dynamic>))
            .toList(),
      );

  Map<String, dynamic> toJson() => {
        'title': title,
        'fullScore': fullScore,
        'scenarioZh': scenarioZh,
        if (vocabLabel != '参考词汇') 'vocabLabel': vocabLabel,
        'vocabHints': vocabHints,
        'dialogueAudio': dialogueAudio,
        if (audioUrls.isNotEmpty) 'audioUrls': audioUrls,
        'dialoguePlayCount': dialoguePlayCount,
        if (dialogueStartSec != null) 'dialogueStartSec': dialogueStartSec,
        if (dialogueEndSec != null) 'dialogueEndSec': dialogueEndSec,
        if (dialogueTranscript != null) 'dialogueTranscript': dialogueTranscript,
        'threeQuestions': threeQuestions.map((e) => e.toJson()).toList(),
        'fiveAnswers': fiveAnswers.map((e) => e.toJson()).toList(),
      };
}

class RolePlayAskItem {
  final String promptZh;
  final int prepareSec;
  final int recordSec;
  final List<String> keyPoints;
  final List<String> references;
  final String computerReplyAudio;
  final String computerReplyTranscript;
  final int? replyPlayCount;
  final int? replyGapMs;
  final double? replyStartSec;
  final double? replyEndSec;

  const RolePlayAskItem({
    required this.promptZh,
    this.prepareSec = 20,
    this.recordSec = 10,
    this.keyPoints = const [],
    this.references = const [],
    required this.computerReplyAudio,
    required this.computerReplyTranscript,
    this.replyPlayCount,
    this.replyGapMs,
    this.replyStartSec,
    this.replyEndSec,
  });

  factory RolePlayAskItem.fromJson(Map<String, dynamic> j) => RolePlayAskItem(
        promptZh: j['promptZh'] as String? ?? '',
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 20,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 10,
        keyPoints: (j['keyPoints'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        references: (j['references'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        computerReplyAudio: j['computerReplyAudio'] as String? ?? '',
        computerReplyTranscript: j['computerReplyTranscript'] as String? ?? '',
        replyPlayCount: (j['replyPlayCount'] as num?)?.toInt(),
        replyGapMs: (j['replyGapMs'] as num?)?.toInt(),
        replyStartSec: (j['replyStartSec'] as num?)?.toDouble(),
        replyEndSec: (j['replyEndSec'] as num?)?.toDouble(),
      );

  Map<String, dynamic> toJson() => {
        'promptZh': promptZh,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        'keyPoints': keyPoints,
        'references': references,
        'computerReplyAudio': computerReplyAudio,
        'computerReplyTranscript': computerReplyTranscript,
        if (replyPlayCount != null) 'replyPlayCount': replyPlayCount,
        if (replyGapMs != null) 'replyGapMs': replyGapMs,
        if (replyStartSec != null) 'replyStartSec': replyStartSec,
        if (replyEndSec != null) 'replyEndSec': replyEndSec,
      };
}

class RolePlayAnswerItem {
  final String questionAudio;
  final String questionEn;
  final int prepareSec;
  final int recordSec;
  final List<String> keyPoints;
  final List<String> references;
  final int? questionPlayCount;
  final int? questionGapMs;
  final bool? includesLeadIn;
  final double? questionStartSec;
  final double? questionEndSec;

  const RolePlayAnswerItem({
    required this.questionAudio,
    required this.questionEn,
    this.prepareSec = 10,
    this.recordSec = 10,
    this.keyPoints = const [],
    this.references = const [],
    this.questionPlayCount,
    this.questionGapMs,
    this.includesLeadIn,
    this.questionStartSec,
    this.questionEndSec,
  });

  factory RolePlayAnswerItem.fromJson(Map<String, dynamic> j) =>
      RolePlayAnswerItem(
        questionAudio: j['questionAudio'] as String? ?? '',
        questionEn: j['questionEn'] as String? ?? '',
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 10,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 10,
        keyPoints: (j['keyPoints'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        references: (j['references'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        questionPlayCount: (j['questionPlayCount'] as num?)?.toInt(),
        questionGapMs: (j['questionGapMs'] as num?)?.toInt(),
        includesLeadIn: j['includesLeadIn'] as bool?,
        questionStartSec: (j['questionStartSec'] as num?)?.toDouble(),
        questionEndSec: (j['questionEndSec'] as num?)?.toDouble(),
      );

  Map<String, dynamic> toJson() => {
        'questionAudio': questionAudio,
        'questionEn': questionEn,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        'keyPoints': keyPoints,
        'references': references,
        if (questionPlayCount != null) 'questionPlayCount': questionPlayCount,
        if (questionGapMs != null) 'questionGapMs': questionGapMs,
        if (includesLeadIn != null) 'includesLeadIn': includesLeadIn,
        if (questionStartSec != null) 'questionStartSec': questionStartSec,
        if (questionEndSec != null) 'questionEndSec': questionEndSec,
      };
}

class KeywordHint {
  final String en;
  final String zh;

  const KeywordHint({required this.en, required this.zh});

  factory KeywordHint.fromDynamic(dynamic raw) {
    if (raw is Map<String, dynamic>) {
      return KeywordHint(
        en: raw['en'] as String? ?? '',
        zh: raw['zh'] as String? ?? '',
      );
    }
    final s = raw.toString();
    final m = RegExp(r'^(.+?)\s*[（(](.+?)[)）]\s*$').firstMatch(s);
    if (m != null) {
      return KeywordHint(en: m.group(1)!.trim(), zh: m.group(2)!.trim());
    }
    return KeywordHint(en: s, zh: '');
  }

  Map<String, dynamic> toJson() => {'en': en, 'zh': zh};
}

class PartCData {
  final String title;
  final double fullScore;
  final String storyHintZh;
  final List<KeywordHint> keywords;
  final String storyAudio;
  final List<String> audioUrls;
  final double? firstPlayStartSec;
  final double? firstPlayEndSec;
  final double? secondPlayStartSec;
  final double? secondPlayEndSec;
  final String? storyTranscript;
  final int? synopsisReadSec;
  final int? interPlayGapSec;
  final int? retellCountdownSec;
  final int playCount;
  final int prepareSec;
  final int recordSec;
  final List<String> keyPoints;
  final String? sampleAnswer;

  const PartCData({
    required this.title,
    this.fullScore = 24,
    required this.storyHintZh,
    required this.keywords,
    required this.storyAudio,
    this.audioUrls = const [],
    this.firstPlayStartSec,
    this.firstPlayEndSec,
    this.secondPlayStartSec,
    this.secondPlayEndSec,
    this.storyTranscript,
    this.synopsisReadSec,
    this.interPlayGapSec,
    this.retellCountdownSec,
    this.playCount = 2,
    this.prepareSec = 60,
    this.recordSec = 120,
    required this.keyPoints,
    this.sampleAnswer,
  });

  factory PartCData.fromJson(Map<String, dynamic> j) => PartCData(
        title: j['title'] as String? ?? 'Part C Retelling',
        fullScore: (j['fullScore'] as num?)?.toDouble() ?? 24,
        storyHintZh: j['storyHintZh'] as String? ?? '',
        keywords: (j['keywords'] as List<dynamic>? ?? [])
            .map(KeywordHint.fromDynamic)
            .toList(),
        storyAudio: j['storyAudio'] as String? ?? 'media/partC/story.mp3',
        audioUrls: (j['audioUrls'] as List<dynamic>?)
                ?.map((e) => e.toString().trim())
                .where((s) => s.isNotEmpty)
                .toList() ??
            const [],
        firstPlayStartSec: (j['firstPlayStartSec'] as num?)?.toDouble(),
        firstPlayEndSec: (j['firstPlayEndSec'] as num?)?.toDouble(),
        secondPlayStartSec: (j['secondPlayStartSec'] as num?)?.toDouble(),
        secondPlayEndSec: (j['secondPlayEndSec'] as num?)?.toDouble(),
        storyTranscript: j['storyTranscript'] as String?,
        synopsisReadSec: (j['synopsisReadSec'] as num?)?.toInt(),
        interPlayGapSec: (j['interPlayGapSec'] as num?)?.toInt(),
        retellCountdownSec: (j['retellCountdownSec'] as num?)?.toInt(),
        playCount: (j['playCount'] as num?)?.toInt() ?? 2,
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 60,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 120,
        keyPoints: (j['keyPoints'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        sampleAnswer: j['sampleAnswer'] as String?,
      );

  Map<String, dynamic> toJson() => {
        'title': title,
        'fullScore': fullScore,
        'storyHintZh': storyHintZh,
        'keywords': keywords.map((e) => e.toJson()).toList(),
        'storyAudio': storyAudio,
        if (audioUrls.isNotEmpty) 'audioUrls': audioUrls,
        if (firstPlayStartSec != null) 'firstPlayStartSec': firstPlayStartSec,
        if (firstPlayEndSec != null) 'firstPlayEndSec': firstPlayEndSec,
        if (secondPlayStartSec != null)
          'secondPlayStartSec': secondPlayStartSec,
        if (secondPlayEndSec != null) 'secondPlayEndSec': secondPlayEndSec,
        if (storyTranscript != null) 'storyTranscript': storyTranscript,
        if (synopsisReadSec != null) 'synopsisReadSec': synopsisReadSec,
        if (interPlayGapSec != null) 'interPlayGapSec': interPlayGapSec,
        if (retellCountdownSec != null)
          'retellCountdownSec': retellCountdownSec,
        'playCount': playCount,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        'keyPoints': keyPoints,
        if (sampleAnswer != null) 'sampleAnswer': sampleAnswer,
      };
}

class OnlinePaperEntry {
  final String id;
  final String title;
  final String url;
  final String? assetPath;
  final String? topic;
  final String? category;
  final String? sourceType;
  final String? sourceLabel;
  final String? posterUrl;
  final int? year;
  final String? set;
  final bool hasPartAVideo;
  final bool isRealExam;
  final String? createdAt;

  const OnlinePaperEntry({
    required this.id,
    required this.title,
    required this.url,
    this.assetPath,
    this.topic,
    this.category,
    this.sourceType,
    this.sourceLabel,
    this.posterUrl,
    this.year,
    this.set,
    this.hasPartAVideo = false,
    this.isRealExam = false,
    this.createdAt,
  });

  factory OnlinePaperEntry.fromJson(Map<String, dynamic> j) =>
      OnlinePaperEntry(
        id: j['id'] as String? ?? '',
        title: j['title'] as String? ?? '',
        url: j['url'] as String? ?? '',
        assetPath: j['assetPath'] as String?,
        topic: j['topic'] as String?,
        category: j['category'] as String?,
        sourceType: j['sourceType'] as String?,
        sourceLabel: j['sourceLabel'] as String?,
        posterUrl: j['posterUrl'] as String?,
        year: (j['year'] as num?)?.toInt(),
        set: j['set'] as String?,
        hasPartAVideo: j['hasPartAVideo'] as bool? ?? false,
        isRealExam: j['isRealExam'] as bool? ?? false,
        createdAt: j['createdAt'] as String?,
      );
}
