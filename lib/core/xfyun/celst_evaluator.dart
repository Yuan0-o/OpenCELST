import '../auth/xf_key_pool.dart';
import '../audio/dual_track_recorder.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';
import 'xf_iat_client.dart';
import 'xf_ise_client.dart';
import 'xf_spark_grader.dart';

/// Unified evaluator that automatically uses XfKeyPool failover when keys exist,
/// or produces realistic interactive demo diagnostics before keys are configured.
class CelstEvaluator {
  final XfKeyPool keyPool;
  final XfIseClient _ise = XfIseClient();
  final XfIatClient _iat = XfIatClient();
  final XfSparkGrader _spark = XfSparkGrader();

  CelstEvaluator(this.keyPool);

  Future<PartAResult> evaluatePartA({
    required PartAData partA,
    required RecordedAudio audio,
  }) async {
    if (keyPool.hasKeys && audio.pcmBytes.isNotEmpty) {
      try {
        return await keyPool.runWithFailover(
          (cred) => _ise.evaluateReadAloud(
            cred: cred,
            category: 'read_chapter',
            text: partA.text,
            pcmBytes: audio.pcmBytes,
            fullScore: partA.fullScore,
            recordingWav: audio.wavBytes,
          ),
        );
      } catch (e) {
        return _demoPartA(
          partA,
          audio,
          note: '讯飞评测暂不可用（$e），已切换本地演示评分',
        );
      }
    }
    return _demoPartA(
      partA,
      audio,
      note: '当前为本地演示评分模式（配置 XF_KEY_POOL_B64 或手动添加讯飞 Key 后自动切换真实评测）',
    );
  }

  Future<OpenQuestionResult> evaluateOpenQuestion({
    required String label,
    required String taskType,
    required String prompt,
    required List<String> keyPoints,
    required double fullScore,
    required String referenceAnswer,
    required RecordedAudio audio,
  }) async {
    if (keyPool.hasKeys && audio.pcmBytes.isNotEmpty) {
      try {
        final transcript = await keyPool.runWithFailover(
          (cred) => _iat.transcribeLongEnglish(cred: cred, pcmBytes: audio.pcmBytes),
        );
        final grade = await keyPool.runWithFailover(
          (cred) => _spark.gradeOpenAnswer(
            cred: cred,
            taskType: taskType,
            prompt: prompt,
            studentTranscript: transcript,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
          ),
        );
        return OpenQuestionResult(
          label: label,
          prompt: prompt,
          transcript: transcript,
          score: grade.score,
          fullScore: fullScore,
          keyPointsHit: grade.keyPointsHit,
          keyPointsMissed: grade.keyPointsMissed,
          feedback: grade.feedback,
          referenceAnswer: referenceAnswer,
          isDemoScore: false,
          recordingWav: audio.wavBytes,
        );
      } catch (e) {
        return _demoOpen(
          label: label,
          prompt: prompt,
          keyPoints: keyPoints,
          fullScore: fullScore,
          referenceAnswer: referenceAnswer,
          audio: audio,
          note: '真实评卷异常（$e），暂以演示评分展示',
        );
      }
    }
    return _demoOpen(
      label: label,
      prompt: prompt,
      keyPoints: keyPoints,
      fullScore: fullScore,
      referenceAnswer: referenceAnswer,
      audio: audio,
      note: '演示评分模式：填入讯飞 Key 后自动启用语音听写与星火 Lite 判分',
    );
  }

  PartAResult _demoPartA(
    PartAData partA,
    RecordedAudio audio, {
    required String note,
  }) {
    final rawWords = partA.text
        .split(RegExp(r'\s+'))
        .where((w) => w.isNotEmpty)
        .toList();
    final totalFrames = audio.durationMs > 0 ? audio.durationMs ~/ 10 : rawWords.length * 42;
    final perWord = rawWords.isEmpty ? 40 : (totalFrames / rawWords.length).clamp(20, 80).round();
    final words = <WordEvalResult>[];

    for (var i = 0; i < rawWords.length; i++) {
      final w = rawWords[i];
      final clean = w.toLowerCase().replaceAll(RegExp(r'[^a-z]'), '');
      final beg = i * perWord;
      final end = beg + perWord;
      if (clean == 'history') {
        words.add(WordEvalResult(
          word: w,
          score: 54,
          dpMessage: 0,
          begPosFrames: beg,
          endPosFrames: end,
          ipaHint: '/ˈhɪstəri/',
          phonemeNote: '首音 /h/ 送气偏弱，尾音节 /ə/ 含糊不清，建议放慢语速重读第一音节。',
        ));
      } else if (clean == 'thousands' || clean == 'medicine') {
        words.add(WordEvalResult(
          word: w,
          score: 76,
          dpMessage: 0,
          begPosFrames: beg,
          endPosFrames: end,
          ipaHint: clean == 'thousands' ? '/ˈθaʊzəndz/' : '/ˈmedɪsn/',
          phonemeNote: '基本准确，可进一步打磨重音与尾音清晰度。',
        ));
      } else if (clean == 'still' && i > 20) {
        words.add(WordEvalResult(
          word: w,
          score: 0,
          dpMessage: 16,
          begPosFrames: beg,
          endPosFrames: end,
          ipaHint: '/stɪl/',
          phonemeNote: '漏读示例：请完整朗读每个单词。',
        ));
      } else {
        words.add(WordEvalResult(
          word: w,
          score: 92,
          dpMessage: 0,
          begPosFrames: beg,
          endPosFrames: end,
          phonemeNote: '发音饱满清晰。',
        ));
      }
    }

    return PartAResult(
      score20: 18.0,
      accuracy: 89.2,
      fluency: 91.5,
      integrity: 94.0,
      isDemoScore: true,
      statusNote: note,
      words: words,
      recordingWav: audio.wavBytes,
    );
  }

  OpenQuestionResult _demoOpen({
    required String label,
    required String prompt,
    required List<String> keyPoints,
    required double fullScore,
    required String referenceAnswer,
    required RecordedAudio audio,
    required String note,
  }) {
    final hitCount = keyPoints.isEmpty ? 0 : (keyPoints.length * 0.75).ceil().clamp(1, keyPoints.length);
    final hit = keyPoints.take(hitCount).toList();
    final missed = keyPoints.skip(hitCount).toList();
    final score = ((fullScore * 0.85) * 2).round() / 2.0;
    return OpenQuestionResult(
      label: label,
      prompt: prompt,
      transcript: referenceAnswer.isNotEmpty
          ? '（演示模式示例转写）$referenceAnswer'
          : '（演示模式：未接入真实听写）',
      score: score.clamp(0.0, fullScore),
      fullScore: fullScore,
      keyPointsHit: hit,
      keyPointsMissed: missed,
      feedback: note,
      referenceAnswer: referenceAnswer,
      isDemoScore: true,
      recordingWav: audio.wavBytes,
    );
  }
}
