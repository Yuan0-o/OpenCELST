import 'dart:typed_data';

class CelstPaper {
  final int schemaVersion;
  final String id;
  final String title;
  final String? description;
  final PartAData partA;
  final PartBData partB;
  final PartCData partC;

  /// Extracted in-memory audio & video files keyed by relative path inside .celst.zip
  /// e.g. "audio/partA.mp3" -> Uint8List, "video/partA.mp4" -> Uint8List
  final Map<String, Uint8List> audioAssets;

  const CelstPaper({
    this.schemaVersion = 1,
    required this.id,
    required this.title,
    this.description,
    required this.partA,
    required this.partB,
    required this.partC,
    this.audioAssets = const {},
  });

  Uint8List? get partAVideoBytes {
    final key = partA.videoAsset;
    if (key != null && audioAssets[key]?.isNotEmpty == true) {
      return audioAssets[key];
    }
    final fallback = audioAssets['video/partA.mp4'];
    return (fallback != null && fallback.isNotEmpty) ? fallback : null;
  }

  bool get hasPartAVideo =>
      partAVideoBytes != null || (partA.videoUrl?.trim().isNotEmpty ?? false);

  factory CelstPaper.fromJson(
    Map<String, dynamic> json, {
    Map<String, Uint8List> audioAssets = const {},
  }) {
    return CelstPaper(
      schemaVersion: (json['schemaVersion'] as num?)?.toInt() ?? 1,
      id: json['id'] as String? ?? 'custom-paper',
      title: json['title'] as String? ?? '未命名模拟卷',
      description: json['description'] as String?,
      partA: PartAData.fromJson(json['partA'] as Map<String, dynamic>),
      partB: PartBData.fromJson(json['partB'] as Map<String, dynamic>),
      partC: PartCData.fromJson(json['partC'] as Map<String, dynamic>),
      audioAssets: audioAssets,
    );
  }

  Map<String, dynamic> toJson() => {
        'schemaVersion': schemaVersion,
        'id': id,
        'title': title,
        if (description != null) 'description': description,
        'partA': partA.toJson(),
        'partB': partB.toJson(),
        'partC': partC.toJson(),
      };

  static CelstPaper demoPaper() {
    return const CelstPaper(
      schemaVersion: 1,
      id: 'celst-demo-01',
      title: '广东高考英语听说模拟卷（内置示范一）',
      description: '内置完整 ABC 三部分示范题（支持直接体验全流程与本地演示评分，导入 AI 生成的 .celst.zip 可带真人级配音原声）',
      partA: PartAData(
        title: 'Part A Reading Aloud（模仿朗读）',
        fullScore: 20,
        modelAudio: 'audio/partA.mp3',
        text:
            'Tea is one of the most popular drinks in the world. It has a history of thousands of years in China. In the past, people only drank tea as medicine to stay healthy. Later, it became a daily drink enjoyed by both rich and poor families. Today, many young people still love sitting together with their friends, drinking warm tea and sharing stories after a busy day at school.',
        highlightSentence: 'It has a history of thousands of years in China.',
        speakerHint: 'British English · 约 135 词/分钟',
        prepareSec: 60,
        recordSec: 55,
      ),
      partB: PartBData(
        title: 'Part B Role Play（角色扮演）',
        fullScore: 16,
        scenarioZh:
            '角色：你是学生李华。任务：（1）向外国同学 Tom 询问他参加学校音乐社团的经历；（2）根据对话内容与电脑回答，回答电脑提出的 5 个问题。',
        vocabHints: ['music club（音乐社团）', 'rehearsal（排练）', 'confidence（自信）'],
        dialogueAudio: 'audio/partB_dialogue.mp3',
        dialogueTranscript:
            'Tom: Hi Li Hua, I joined the school music club last term and it has been amazing. We usually practice playing the guitar and singing together in the art building. Next month we will hold a small concert for the teachers and students.',
        threeQuestions: [
          RolePlayAskItem(
            promptZh: '你是什么时候加入这个社团的？',
            prepareSec: 20,
            recordSec: 10,
            keyPoints: ['when', 'join', 'club'],
            references: ['When did you join the club?'],
            computerReplyAudio: 'audio/partB_reply1.mp3',
            computerReplyTranscript: 'I joined the music club in September 2025.',
          ),
          RolePlayAskItem(
            promptZh: '你们平时每周练习几次？',
            prepareSec: 20,
            recordSec: 10,
            keyPoints: ['how often', 'practice', 'week'],
            references: ['How often do you practice every week?'],
            computerReplyAudio: 'audio/partB_reply2.mp3',
            computerReplyTranscript:
                'We practice twice a week, every Wednesday and Friday afternoon.',
          ),
          RolePlayAskItem(
            promptZh: '参加社团给你带来了什么收获？',
            prepareSec: 20,
            recordSec: 10,
            keyPoints: ['what', 'gain', 'learn', 'benefit'],
            references: ['What have you gained from joining the club?'],
            computerReplyAudio: 'audio/partB_reply3.mp3',
            computerReplyTranscript:
                'I made many new friends and became much more confident on stage.',
          ),
        ],
        fiveAnswers: [
          RolePlayAnswerItem(
            questionAudio: 'audio/partB_q1.mp3',
            questionEn: 'When did Tom join the music club?',
            prepareSec: 10,
            recordSec: 10,
            keyPoints: ['September 2025'],
            references: ['In September 2025.', 'He joined it in September 2025.'],
          ),
          RolePlayAnswerItem(
            questionAudio: 'audio/partB_q2.mp3',
            questionEn: 'Where do the club members usually practice?',
            prepareSec: 10,
            recordSec: 10,
            keyPoints: ['art building'],
            references: ['In the art building.', 'They usually practice in the art building.'],
          ),
          RolePlayAnswerItem(
            questionAudio: 'audio/partB_q3.mp3',
            questionEn: 'How often do they practice every week?',
            prepareSec: 10,
            recordSec: 10,
            keyPoints: ['twice a week', 'Wednesday and Friday'],
            references: ['Twice a week, every Wednesday and Friday afternoon.'],
          ),
          RolePlayAnswerItem(
            questionAudio: 'audio/partB_q4.mp3',
            questionEn: 'What will the club hold next month?',
            prepareSec: 10,
            recordSec: 10,
            keyPoints: ['small concert', 'teachers and students'],
            references: ['A small concert for the teachers and students.'],
          ),
          RolePlayAnswerItem(
            questionAudio: 'audio/partB_q5.mp3',
            questionEn: 'What did Tom gain from joining the club?',
            prepareSec: 10,
            recordSec: 10,
            keyPoints: ['friends', 'confident'],
            references: ['He made many new friends and became more confident on stage.'],
          ),
        ],
      ),
      partC: PartCData(
        title: 'Part C Retelling（故事复述）',
        fullScore: 24,
        storyHintZh:
            '梗概：Tom 去年参加了学校的音乐节。一开始他非常紧张，甚至在台上忘了歌词；但在队友们的鼓励下，他重新找回自信，顺利完成了演出并获得了奖项。',
        keywords: [
          KeywordHint(en: 'music festival', zh: '音乐节'),
          KeywordHint(en: 'nervous', zh: '紧张的'),
          KeywordHint(en: 'forget lyrics', zh: '忘记歌词'),
          KeywordHint(en: 'encourage', zh: '鼓励'),
          KeywordHint(en: 'win a prize', zh: '获奖'),
        ],
        storyAudio: 'audio/partC_story.mp3',
        storyTranscript:
            'Last year, Tom took part in the school music festival with his band. Before the show, they practiced hard every afternoon for a month. When Tom walked onto the stage, he saw hundreds of students watching him and suddenly felt very nervous. During the first minute, he even forgot the lyrics of the song. Luckily, his teammates smiled warmly and encouraged him to keep going. Tom took a deep breath, regained his confidence, and sang wonderfully. In the end, their band finished the performance successfully and won first prize.',
        playCount: 2,
        prepareSec: 60,
        recordSec: 110,
        keyPoints: [
          'Tom took part in the school music festival last year',
          'He practiced hard with his band for a month',
          'He saw many students and felt very nervous on stage',
          'He forgot the lyrics at first',
          'His teammates encouraged him warmly',
          'He regained confidence and sang wonderfully',
          'They finished the performance and won first prize',
        ],
        sampleAnswer:
            'Last year, Tom joined his school music festival with his band after practicing for a whole month. However, when he stood on stage in front of many students, he became so nervous that he forgot the lyrics. Fortunately, his teammates smiled and encouraged him not to give up. Taking a deep breath, Tom got his confidence back and completed the song successfully. Finally, their band won first prize.',
      ),
    );
  }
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
}

class PartAData {
  final String title;
  final double fullScore;
  final String modelAudio;
  final String? videoAsset;
  final String? videoUrl;
  final bool burnedInSubtitles;
  final List<SubtitleCue> subtitles;
  final String text;
  final String? highlightSentence;
  final String? speakerHint;
  final int prepareSec;
  final int recordSec;

  const PartAData({
    required this.title,
    this.fullScore = 20,
    required this.modelAudio,
    this.videoAsset,
    this.videoUrl,
    this.burnedInSubtitles = false,
    this.subtitles = const [],
    required this.text,
    this.highlightSentence,
    this.speakerHint,
    this.prepareSec = 60,
    this.recordSec = 55,
  });

  factory PartAData.fromJson(Map<String, dynamic> j) => PartAData(
        title: j['title'] as String? ?? 'Part A Reading Aloud',
        fullScore: (j['fullScore'] as num?)?.toDouble() ?? 20,
        modelAudio: j['modelAudio'] as String? ?? 'audio/partA.mp3',
        videoAsset: j['videoAsset'] as String?,
        videoUrl: j['videoUrl'] as String?,
        burnedInSubtitles: j['burnedInSubtitles'] as bool? ?? false,
        subtitles: (j['subtitles'] as List<dynamic>? ?? const [])
            .whereType<Map<String, dynamic>>()
            .map(SubtitleCue.fromJson)
            .toList(),
        text: j['text'] as String? ?? '',
        highlightSentence: j['highlightSentence'] as String?,
        speakerHint: j['speakerHint'] as String?,
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 60,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 55,
      );

  Map<String, dynamic> toJson() => {
        'title': title,
        'fullScore': fullScore,
        'modelAudio': modelAudio,
        if (videoAsset != null) 'videoAsset': videoAsset,
        if (videoUrl != null) 'videoUrl': videoUrl,
        if (burnedInSubtitles) 'burnedInSubtitles': true,
        if (subtitles.isNotEmpty)
          'subtitles': subtitles.map((e) => e.toJson()).toList(),
        'text': text,
        if (highlightSentence != null) 'highlightSentence': highlightSentence,
        if (speakerHint != null) 'speakerHint': speakerHint,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
      };
}

class PartBData {
  final String title;
  final double fullScore;
  final String scenarioZh;
  final List<String> vocabHints;
  final String dialogueAudio;
  final String? dialogueTranscript;
  final List<RolePlayAskItem> threeQuestions;
  final List<RolePlayAnswerItem> fiveAnswers;

  const PartBData({
    required this.title,
    this.fullScore = 16,
    required this.scenarioZh,
    this.vocabHints = const [],
    required this.dialogueAudio,
    this.dialogueTranscript,
    required this.threeQuestions,
    required this.fiveAnswers,
  });

  factory PartBData.fromJson(Map<String, dynamic> j) => PartBData(
        title: j['title'] as String? ?? 'Part B Role Play',
        fullScore: (j['fullScore'] as num?)?.toDouble() ?? 16,
        scenarioZh: j['scenarioZh'] as String? ?? '',
        vocabHints: (j['vocabHints'] as List<dynamic>?)
                ?.map((e) => e.toString())
                .toList() ??
            const [],
        dialogueAudio: j['dialogueAudio'] as String? ?? 'audio/partB_dialogue.mp3',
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
        'vocabHints': vocabHints,
        'dialogueAudio': dialogueAudio,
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

  const RolePlayAskItem({
    required this.promptZh,
    this.prepareSec = 20,
    this.recordSec = 10,
    this.keyPoints = const [],
    this.references = const [],
    required this.computerReplyAudio,
    required this.computerReplyTranscript,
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
      );

  Map<String, dynamic> toJson() => {
        'promptZh': promptZh,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        'keyPoints': keyPoints,
        'references': references,
        'computerReplyAudio': computerReplyAudio,
        'computerReplyTranscript': computerReplyTranscript,
      };
}

class RolePlayAnswerItem {
  final String questionAudio;
  final String questionEn;
  final int prepareSec;
  final int recordSec;
  final List<String> keyPoints;
  final List<String> references;

  const RolePlayAnswerItem({
    required this.questionAudio,
    required this.questionEn,
    this.prepareSec = 10,
    this.recordSec = 10,
    this.keyPoints = const [],
    this.references = const [],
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
      );

  Map<String, dynamic> toJson() => {
        'questionAudio': questionAudio,
        'questionEn': questionEn,
        'prepareSec': prepareSec,
        'recordSec': recordSec,
        'keyPoints': keyPoints,
        'references': references,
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
  final String? storyTranscript;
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
    this.storyTranscript,
    this.playCount = 2,
    this.prepareSec = 60,
    this.recordSec = 110,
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
        storyAudio: j['storyAudio'] as String? ?? 'audio/partC_story.mp3',
        storyTranscript: j['storyTranscript'] as String?,
        playCount: (j['playCount'] as num?)?.toInt() ?? 2,
        prepareSec: (j['prepareSec'] as num?)?.toInt() ?? 60,
        recordSec: (j['recordSec'] as num?)?.toInt() ?? 110,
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
        if (storyTranscript != null) 'storyTranscript': storyTranscript,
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
  final String? topic;
  final String? createdAt;

  const OnlinePaperEntry({
    required this.id,
    required this.title,
    required this.url,
    this.topic,
    this.createdAt,
  });

  factory OnlinePaperEntry.fromJson(Map<String, dynamic> j) =>
      OnlinePaperEntry(
        id: j['id'] as String? ?? '',
        title: j['title'] as String? ?? '',
        url: j['url'] as String? ?? '',
        topic: j['topic'] as String?,
        createdAt: j['createdAt'] as String?,
      );
}
