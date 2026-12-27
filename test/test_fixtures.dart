import 'package:opencelst/core/models/celst_paper.dart';

/// Test-only paper fixture used by unit and widget tests.
/// Production builds bundle the 48 real Guangdong CELST papers (2016–2026) in `assets/papers/`.
CelstPaper buildTestPaper() {
  return const CelstPaper(
    id: 'test-fixture-paper',
    title: '测试用英语听说模拟卷',
    description: '仅用于单元测试与界面布局测试的固定夹具试卷。',
    partA: PartAData(
      title: 'Part A Reading Aloud（模仿朗读）',
      fullScore: 20,
      modelAudio: 'media/partA/audio.mp3',
      text:
          'Reading every morning helps students build a steady habit. A short passage read aloud improves pronunciation and rhythm over time. Listening closely before speaking makes each phrase sound clearer and more natural.',
      highlightSentence:
          'A short passage read aloud improves pronunciation and rhythm over time.',
      speakerHint: 'Test fixture · British English',
      prepareSec: 60,
      recordSec: 60,
    ),
    partB: PartBData(
      title: 'Part B Role Play（角色扮演）',
      fullScore: 16,
      scenarioZh:
          '角色：你是学生李华。任务：（1）向同学 Tom 询问学校英语角活动；（2）回答电脑提出的 5 个问题。',
      vocabHints: ['English corner（英语角）', 'practice（练习）'],
      dialogueAudio: 'media/partB/dialogue.mp3',
      dialogueTranscript:
          'Tom: Hi Li Hua, I joined the school English corner last month. We meet in the library every Thursday afternoon to discuss short articles.',
      threeQuestions: [
        RolePlayAskItem(
          promptZh: '你是什么时候加入英语角的？',
          prepareSec: 20,
          recordSec: 10,
          keyPoints: ['when', 'join', 'corner'],
          references: ['When did you join the English corner?'],
          computerReplyAudio: 'media/partB/reply1.mp3',
          computerReplyTranscript: 'I joined it last month.',
        ),
        RolePlayAskItem(
          promptZh: '你们平时每周在哪里聚会？',
          prepareSec: 20,
          recordSec: 10,
          keyPoints: ['where', 'meet', 'week'],
          references: ['Where do you usually meet every week?'],
          computerReplyAudio: 'media/partB/reply2.mp3',
          computerReplyTranscript: 'We usually meet in the school library.',
        ),
        RolePlayAskItem(
          promptZh: '参加活动给你带来了什么帮助？',
          prepareSec: 20,
          recordSec: 10,
          keyPoints: ['how', 'help', 'benefit'],
          references: ['How has the activity helped you?'],
          computerReplyAudio: 'media/partB/reply3.mp3',
          computerReplyTranscript: 'It helped me speak more fluently.',
        ),
      ],
      fiveAnswers: [
        RolePlayAnswerItem(
          questionAudio: 'media/partB/question1.mp3',
          questionEn: 'When did Tom join the English corner?',
          prepareSec: 10,
          recordSec: 10,
          keyPoints: ['last month'],
          references: ['Last month.'],
        ),
        RolePlayAnswerItem(
          questionAudio: 'media/partB/question2.mp3',
          questionEn: 'Where do the members meet?',
          prepareSec: 10,
          recordSec: 10,
          keyPoints: ['library'],
          references: ['In the school library.'],
        ),
        RolePlayAnswerItem(
          questionAudio: 'media/partB/question3.mp3',
          questionEn: 'Which day do they meet every week?',
          prepareSec: 10,
          recordSec: 10,
          keyPoints: ['Thursday afternoon'],
          references: ['Every Thursday afternoon.'],
        ),
        RolePlayAnswerItem(
          questionAudio: 'media/partB/question4.mp3',
          questionEn: 'What do they discuss together?',
          prepareSec: 10,
          recordSec: 10,
          keyPoints: ['short articles'],
          references: ['They discuss short articles.'],
        ),
        RolePlayAnswerItem(
          questionAudio: 'media/partB/question5.mp3',
          questionEn: 'How did the activity help Tom?',
          prepareSec: 10,
          recordSec: 10,
          keyPoints: ['speak more fluently'],
          references: ['It helped him speak more fluently.'],
        ),
      ],
    ),
    partC: PartCData(
      title: 'Part C Retelling（故事复述）',
      fullScore: 24,
      storyHintZh:
          '梗概：Tom 参加了校园演讲比赛。起初他很紧张，但在同学鼓励下顺利完成演讲并获得认可。',
      keywords: [
        KeywordHint(en: 'speech contest', zh: '演讲比赛'),
        KeywordHint(en: 'nervous', zh: '紧张的'),
        KeywordHint(en: 'encourage', zh: '鼓励'),
        KeywordHint(en: 'confident', zh: '自信的'),
        KeywordHint(en: 'applause', zh: '掌声'),
      ],
      storyAudio: 'media/partC/story.mp3',
      storyTranscript:
          'Last Friday, Tom entered a school speech contest. Before going on stage, he felt nervous because it was his first time speaking before a large crowd. His classmates smiled and encouraged him to relax. When Tom started speaking, he took a deep breath and spoke clearly. Gradually he became confident and finished his speech smoothly. The audience gave him warm applause.',
      playCount: 2,
      prepareSec: 60,
      recordSec: 120,
      keyPoints: [
        'Tom entered a school speech contest last Friday',
        'He felt nervous before going on stage',
        'His classmates encouraged him to relax',
        'He spoke clearly and became confident',
        'The audience gave him warm applause',
      ],
      sampleAnswer:
          'Last Friday, Tom joined a school speech contest. At first he felt nervous, but his classmates encouraged him. He took a deep breath, spoke clearly, and grew confident. In the end, the audience gave him warm applause.',
    ),
  );
}
