import 'dart:convert';

import 'package:http/http.dart' as http;

import '../ai/gemini_client.dart';
import '../ai/openai_compat_client.dart';
import '../audio/dual_track_recorder.dart';
import '../audio/pcm_wav_utils.dart';
import '../auth/xf_key_pool.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';
import 'xf_iat_client.dart';
import 'xf_ise_client.dart';
import 'xf_spark_grader.dart';

/// Unified evaluator that:
/// 1) Runs batch grading ONLY AFTER all exam recordings finish (zero mid-exam network jitter)
/// 2) Uses iFlytek ISE/IAT + Gemini/OpenAI-compat/Spark-X2.6-4B grading with XfKeyPool automatic failover
/// 3) Falls back cleanly to local demo scoring when no keys are configured
class CelstEvaluator {
  static const String noSpeechOpenFeedback =
      '未检测到朗读或有效语音（静音/空录音），本题计 0 分，请检查麦克风权限或调高录音音量后重试';

  static bool hasMeaningfulTranscript(String transcript) =>
      RegExp(r'[A-Za-z0-9]').hasMatch(transcript);

  final XfKeyPool keyPool;
  final String Function()? geminiKeyProvider;
  final GeminiClient Function(String apiKey)? geminiClientFactory;
  final OpenAiCompatClient? Function()? openAiClientProvider;
  final XfSparkGrader? Function()? sparkGraderProvider;
  final String Function()? backendBaseUrlProvider;
  final String Function()? backendTokenProvider;
  final http.Client? httpClient;
  final XfIseClient _ise = XfIseClient();
  final XfIatClient _iat = XfIatClient();
  final XfSparkGrader _spark = XfSparkGrader();

  CelstEvaluator(
    this.keyPool, {
    this.geminiKeyProvider,
    this.geminiClientFactory,
    this.openAiClientProvider,
    this.sparkGraderProvider,
    this.backendBaseUrlProvider,
    this.backendTokenProvider,
    this.httpClient,
  });

  /// Batch uploads and evaluates ALL recordings collected during one full CELST exam sitting.
  Future<ExamRecord> evaluateFullExamBatch({
    required CelstPaper paper,
    required ExamRecordingBundle bundle,
    required String candidateNo,
    required int elapsedMs,
    void Function(int completed, int total, String stageLabel)? onProgress,
  }) async {
    final total = bundle.totalItems;
    var done = 0;

    onProgress?.call(done, total, '正在上传评分：Part A 模仿朗读...');
    final partA = await evaluatePartA(
      partA: paper.partA,
      audio: bundle.partAAudio,
    );
    done += 1;
    onProgress?.call(done, total, 'Part A 评分完成');

    final partBResults = List<OpenQuestionResult?>.filled(bundle.partBItems.length, null);
    // Evaluate Part B sequentially to avoid 10114/11202 concurrency throttling and key failover races.
    const concurrency = 1;
    var nextIdx = 0;

    Future<void> worker() async {
      while (true) {
        final idx = nextIdx;
        if (idx >= bundle.partBItems.length) break;
        nextIdx += 1;
        final item = bundle.partBItems[idx];
        onProgress?.call(done, total, '正在上传评分：${item.label}...');
        partBResults[idx] = await evaluateOpenQuestion(
          label: item.label,
          taskType: item.taskType,
          prompt: item.prompt,
          keyPoints: item.keyPoints,
          fullScore: item.fullScore,
          referenceAnswer: item.referenceAnswer,
          audio: item.audio,
        );
        done += 1;
        onProgress?.call(done, total, '${item.label} 评分完成');
      }
    }

    await Future.wait(List.generate(concurrency, (_) => worker()));

    onProgress?.call(done, total, '正在上传评分：Part C 故事复述（长语音分段听写）...');
    final partC = await evaluateOpenQuestion(
      label: bundle.partCItem.label,
      taskType: bundle.partCItem.taskType,
      prompt: bundle.partCItem.prompt,
      keyPoints: bundle.partCItem.keyPoints,
      fullScore: bundle.partCItem.fullScore,
      referenceAnswer: bundle.partCItem.referenceAnswer,
      audio: bundle.partCItem.audio,
    );
    done += 1;
    onProgress?.call(done, total, '全部 $total 项评分完成，正在生成诊断成绩单');

    return ExamRecord(
      id: 'exam-${DateTime.now().millisecondsSinceEpoch}',
      paperId: paper.id,
      paperTitle: paper.title,
      candidateNo: candidateNo,
      finishedAt: DateTime.now(),
      elapsedMs: elapsedMs,
      partA: partA,
      partBQuestions: partBResults.whereType<OpenQuestionResult>().toList(),
      partC: partC,
      recordingBundle: bundle,
    );
  }

  Future<PartAResult> evaluatePartA({
    required PartAData partA,
    required RecordedAudio audio,
  }) async {
    if (audio.pcmBytes.isEmpty ||
        isPcmEffectivelySilent(audio.pcmBytes) ||
        !hasAudibleSpeech(audio.pcmBytes)) {
      return PartAResult(
        score20: 0.0,
        accuracy: 0.0,
        fluency: 0.0,
        integrity: 0.0,
        isRejected: true,
        exceptInfo: 28689,
        statusNote: describeExceptInfo(28689),
        isDemoScore: false,
        hasError: true,
        words: const [],
        recordingWav: audio.wavBytes,
      );
    }
    if (!keyPool.hasKeys) {
      return _demoPartA(
        partA,
        audio,
        note: '当前为本地演示评分模式（配置 XF_KEY_POOL_B64 或手动添加讯飞 Key 后自动启用真实评测）',
        hasError: false,
      );
    }
    try {
      var res = await keyPool.runWithFailover(
        (cred) => _ise.evaluateReadAloud(
          cred: cred,
          category: 'read_chapter',
          text: partA.text,
          pcmBytes: audio.pcmBytes,
          fullScore: partA.fullScore,
          recordingWav: audio.wavBytes,
        ),
      );
      if ((res.exceptInfo == 28689 || res.exceptInfo == 28673) &&
          computePcmPeak(audio.pcmBytes) >= 400) {
        final boostedPcm = normalizePcmForSpeechEval(
          audio.pcmBytes,
          targetPeak: 26000,
          maxBoost: 6.0,
          trimSilence: true,
        );
        try {
          final retried = await keyPool.runWithFailover(
            (cred) => _ise.evaluateReadAloud(
              cred: cred,
              category: 'read_chapter',
              text: partA.text,
              pcmBytes: boostedPcm,
              fullScore: partA.fullScore,
              recordingWav: audio.wavBytes,
            ),
          );
          if (retried.score20 > res.score20 ||
              (retried.exceptInfo == 0 && res.exceptInfo != 0)) {
            res = retried;
          }
        } catch (_) {}
      }
      return res;
    } catch (e) {
      return _demoPartA(
        partA,
        audio,
        note: '讯飞评测失败（$e），已暂存本地录音，可点击「重新上传评分」重试',
        hasError: true,
      );
    }
  }

  /// Grades an open-ended transcript with strict failover priority:
  /// 1) Gemini (`GeminiClient`)
  /// 2) Optional OpenAI-compatible model (`OpenAiCompatClient`)
  /// 3) iFlytek Xingchen MaaS `Spark-X2.6-4B` HTTP (`XfSparkGrader`)
  /// 4) Optional backend proxy `POST <backendBaseUrl>/api/grade-open` (CORS-free fallback for Web)
  Future<SparkGradeResult> gradeOpenTranscript({
    required String taskType,
    required String prompt,
    required String studentTranscript,
    required List<String> keyPoints,
    required double fullScore,
    String referenceAnswer = '',
  }) async {
    if (!hasMeaningfulTranscript(studentTranscript)) {
      return SparkGradeResult(
        score: 0.0,
        keyPointsHit: const [],
        keyPointsMissed: keyPoints,
        feedback: '未检测到朗读或有效语音，本题计 0 分',
      );
    }

    SparkGradeResult? grade;
    final gradeErrors = <String>[];

    // 1) Gemini first
    final gemKey = geminiKeyProvider?.call().trim() ?? GeminiClient.envApiKey;
    if (gemKey.isNotEmpty) {
      try {
        final gemClient =
            geminiClientFactory?.call(gemKey) ?? GeminiClient(apiKey: gemKey);
        grade = await gemClient.gradeOpenAnswer(
          taskType: taskType,
          prompt: prompt,
          studentTranscript: studentTranscript,
          keyPoints: keyPoints,
          fullScore: fullScore,
          referenceAnswer: referenceAnswer,
        );
      } catch (e) {
        gradeErrors.add('Gemini: ${_sanitizeGradeError(e, gemKey)}');
        // Fall through smoothly to OpenAI-compat / Spark-X2.6-4B / backend proxy.
      }
    }

    // 2) Optional OpenAI-compatible model
    if (grade == null) {
      final OpenAiCompatClient? llmClient = openAiClientProvider?.call() ??
          ((OpenAiCompatClient.envBaseUrl.isNotEmpty &&
                  OpenAiCompatClient.envApiKey.isNotEmpty)
              ? OpenAiCompatClient(
                  baseUrl: OpenAiCompatClient.envBaseUrl,
                  apiKey: OpenAiCompatClient.envApiKey,
                  model: OpenAiCompatClient.envModel,
                )
              : null);
      if (llmClient != null && llmClient.isConfigured) {
        try {
          grade = await llmClient.gradeOpenAnswer(
            taskType: taskType,
            prompt: prompt,
            studentTranscript: studentTranscript,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
          );
        } catch (e) {
          gradeErrors.add(
            '${llmClient.effectiveModel}: ${_sanitizeGradeError(e, llmClient.apiKey)}',
          );
          // Fall through smoothly to Spark-X2.6-4B / backend proxy.
        }
      }
    }

    // 3) iFlytek Xingchen MaaS Spark-X2.6-4B HTTP OpenAI-compatible fallback
    if (grade == null) {
      final XfSparkGrader sparkGrader = sparkGraderProvider?.call() ?? _spark;
      if (sparkGrader.isConfigured) {
        try {
          grade = await sparkGrader.gradeOpenAnswer(
            taskType: taskType,
            prompt: prompt,
            studentTranscript: studentTranscript,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
          );
        } catch (e) {
          gradeErrors.add(
            '星火 ${sparkGrader.model}: ${_sanitizeGradeError(e, sparkGrader.apiKey)}',
          );
        }
      }
    }

    // 4) Optional backend proxy fallback (avoids browser CORS issues against MaaS)
    if (grade == null) {
      final rawBase = (backendBaseUrlProvider?.call() ??
              const String.fromEnvironment('AI_API_BASE_URL'))
          .trim();
      if (rawBase.isNotEmpty) {
        final token = (backendTokenProvider?.call() ??
                const String.fromEnvironment('AI_API_TOKEN'))
            .trim();
        final normalizedBase = rawBase.replaceAll(RegExp(r'/+$'), '');
        final uri = Uri.parse('$normalizedBase/api/grade-open');
        final ownedClient = httpClient == null;
        final client = httpClient ?? http.Client();
        try {
          final resp = await client
              .post(
                uri,
                headers: {
                  'Content-Type': 'application/json',
                  if (token.isNotEmpty) 'X-Access-Token': token,
                },
                body: jsonEncode({
                  'task_type': taskType,
                  'prompt': prompt,
                  'student_transcript': studentTranscript,
                  'key_points': keyPoints,
                  'full_score': fullScore,
                  'reference_answer': referenceAnswer,
                }),
              )
              .timeout(const Duration(seconds: 40));
          final bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
          if (resp.statusCode != 200) {
            throw StateError('HTTP ${resp.statusCode}: $bodyText');
          }
          grade = parseSparkGradeJson(
            bodyText,
            fullScore: fullScore,
            keyPoints: keyPoints,
            throwOnInvalid: true,
          );
        } catch (e) {
          gradeErrors.add('判分后端: ${_sanitizeGradeError(e, token)}');
        } finally {
          if (ownedClient) {
            client.close();
          }
        }
      }
    }

    if (grade == null) {
      if (gradeErrors.isEmpty) {
        throw StateError(
          '未配置开放题判分大模型密钥（SPARK_API_KEY / GEMINI_API_KEY / LLM_API_KEY）',
        );
      }
      throw StateError(gradeErrors.join('；'));
    }
    return grade;
  }

  String _sanitizeGradeError(Object error, String secret) {
    var msg = error.toString();
    final trimmed = secret.trim();
    if (trimmed.isNotEmpty) {
      msg = msg.replaceAll(trimmed, '***');
      msg = msg.replaceAll(Uri.encodeQueryComponent(trimmed), '***');
    }
    msg = msg.replaceAll(
      RegExp(r'Bearer\s+\S+', caseSensitive: false),
      'Bearer ***',
    );
    msg = msg.replaceAllMapped(
      RegExp(
        r'''([?&](?:key|api_key|token|access_token)=)[^&\s"']+''',
        caseSensitive: false,
      ),
      (m) => '${m.group(1)}***',
    );
    return msg;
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
    if (audio.pcmBytes.isEmpty ||
        isPcmEffectivelySilent(audio.pcmBytes) ||
        !hasAudibleSpeech(audio.pcmBytes)) {
      return OpenQuestionResult(
        label: label,
        prompt: prompt,
        transcript: '',
        score: 0.0,
        fullScore: fullScore,
        keyPointsHit: const [],
        keyPointsMissed: keyPoints,
        feedback: noSpeechOpenFeedback,
        referenceAnswer: referenceAnswer,
        isDemoScore: false,
        hasError: true,
        recordingWav: audio.wavBytes,
      );
    }
    if (!keyPool.hasKeys) {
      return _demoOpen(
        label: label,
        prompt: prompt,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
        audio: audio,
        note: '演示评分模式：填入讯飞 Key 后自动启用语音听写与星火 Spark-X2.6-4B / Gemini 判分',
        hasError: false,
      );
    }

    String transcript;
    try {
      transcript = await keyPool.runWithFailover(
        (cred) => _iat.transcribeLongEnglish(cred: cred, pcmBytes: audio.pcmBytes),
      );
      if (!hasMeaningfulTranscript(transcript) && computePcmPeak(audio.pcmBytes) >= 400) {
        final boostedPcm = normalizePcmForSpeechEval(
          audio.pcmBytes,
          targetPeak: 26000,
          maxBoost: 6.0,
          trimSilence: true,
        );
        try {
          transcript = await keyPool.runWithFailover(
            (cred) => _iat.transcribeLongEnglish(cred: cred, pcmBytes: boostedPcm),
          );
        } catch (_) {}
      }
    } catch (e) {
      return _demoOpen(
        label: label,
        prompt: prompt,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
        audio: audio,
        note: '上传评分失败（$e），录音已保留，可点击「重新上传评分」重试',
        hasError: true,
      );
    }

    if (!hasMeaningfulTranscript(transcript)) {
      return OpenQuestionResult(
        label: label,
        prompt: prompt,
        transcript: '',
        score: 0.0,
        fullScore: fullScore,
        keyPointsHit: const [],
        keyPointsMissed: keyPoints,
        feedback: '未检测到朗读或有效英文语音，本题计 0 分，请检查麦克风后重试',
        referenceAnswer: referenceAnswer,
        isDemoScore: false,
        hasError: false,
        recordingWav: audio.wavBytes,
      );
    }

    try {
      final finalGrade = await gradeOpenTranscript(
        taskType: taskType,
        prompt: prompt,
        studentTranscript: transcript,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
      );

      return OpenQuestionResult(
        label: label,
        prompt: prompt,
        transcript: transcript,
        score: finalGrade.score,
        fullScore: fullScore,
        keyPointsHit: finalGrade.keyPointsHit,
        keyPointsMissed: finalGrade.keyPointsMissed,
        feedback: finalGrade.feedback,
        referenceAnswer: referenceAnswer,
        isDemoScore: false,
        hasError: false,
        recordingWav: audio.wavBytes,
      );
    } catch (e) {
      return OpenQuestionResult(
        label: label,
        prompt: prompt,
        transcript: transcript,
        score: 0.0,
        fullScore: fullScore,
        keyPointsHit: const [],
        keyPointsMissed: keyPoints,
        feedback: 'AI 判分失败（$e），录音与转写已保留，可点击「重新上传评分」重试',
        referenceAnswer: referenceAnswer,
        isDemoScore: false,
        hasError: true,
        recordingWav: audio.wavBytes,
      );
    }
  }

  PartAResult _demoPartA(
    PartAData partA,
    RecordedAudio audio, {
    required String note,
    required bool hasError,
  }) {
    final rawWords = partA.text
        .split(RegExp(r'\s+'))
        .where((w) => w.isNotEmpty)
        .toList();
    final totalFrames =
        audio.durationMs > 0 ? audio.durationMs ~/ 10 : rawWords.length * 42;
    final perWord =
        rawWords.isEmpty ? 40 : (totalFrames / rawWords.length).clamp(20, 80).round();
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
          ipaHint: 'HIS-tuh-ree',
          phonemeNote: '首音 h 送气偏弱，尾音节含糊不清，建议放慢语速重读第一音节。',
        ));
      } else if (clean == 'thousands' || clean == 'medicine') {
        words.add(WordEvalResult(
          word: w,
          score: 76,
          dpMessage: 0,
          begPosFrames: beg,
          endPosFrames: end,
          ipaHint: clean == 'thousands' ? 'THOW-zundz' : 'MED-i-sin',
          phonemeNote: '基本准确，可进一步打磨重音与尾音清晰度。',
        ));
      } else if (clean == 'still' && i > 20) {
        words.add(WordEvalResult(
          word: w,
          score: 0,
          dpMessage: 16,
          begPosFrames: beg,
          endPosFrames: end,
          ipaHint: 'STIL',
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
      score20: hasError ? 0.0 : 18.0,
      accuracy: hasError ? 0.0 : 89.2,
      fluency: hasError ? 0.0 : 91.5,
      integrity: hasError ? 0.0 : 94.0,
      isDemoScore: true,
      hasError: hasError,
      statusNote: note,
      words: hasError ? const [] : words,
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
    required bool hasError,
  }) {
    final hitCount = keyPoints.isEmpty
        ? 0
        : (keyPoints.length * 0.75).ceil().clamp(1, keyPoints.length);
    final hit = hasError ? const <String>[] : keyPoints.take(hitCount).toList();
    final missed = hasError ? keyPoints : keyPoints.skip(hitCount).toList();
    final score = hasError ? 0.0 : ((fullScore * 0.85) * 2).round() / 2.0;
    return OpenQuestionResult(
      label: label,
      prompt: prompt,
      transcript: hasError
          ? ''
          : (referenceAnswer.isNotEmpty
              ? '（演示模式示例转写）$referenceAnswer'
              : '（演示模式：未接入真实听写）'),
      score: score.clamp(0.0, fullScore),
      fullScore: fullScore,
      keyPointsHit: hit,
      keyPointsMissed: missed,
      feedback: note,
      referenceAnswer: referenceAnswer,
      isDemoScore: true,
      hasError: hasError,
      recordingWav: audio.wavBytes,
    );
  }
}
