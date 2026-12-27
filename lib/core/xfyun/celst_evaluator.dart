import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import '../ai/ai_provider_channel.dart';
import '../ai/openai_compat_client.dart';
import '../audio/dual_track_recorder.dart';
import '../audio/pcm_wav_utils.dart';
import '../auth/xf_key_pool.dart';
import '../fonts/glyph_guard.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';
import 'xf_iat_client.dart';
import 'xf_ise_client.dart';
import 'xf_spark_grader.dart';

/// Unified evaluator that:
/// 1) Runs batch grading ONLY AFTER all exam recordings finish (zero mid-exam network jitter)
/// 2) Uses iFlytek ISE/IAT + Spark-X2.6-4B (with extensible multi-AI grading channel) and XfKeyPool automatic failover
/// 3) Falls back cleanly to local demo scoring when no keys are configured
class CelstEvaluator {
  static const String noSpeechOpenFeedback =
      '未检测到朗读或有效语音（静音/空录音），本题计 0 分，请检查麦克风权限或调高录音音量后重试';

  static bool hasMeaningfulTranscript(String transcript) =>
      RegExp(r'[A-Za-z0-9]').hasMatch(transcript);

  final XfKeyPool keyPool;
  final OpenAiCompatClient? Function()? openAiClientProvider;
  final XfSparkGrader? Function()? sparkGraderProvider;
  final List<AiLlmProvider> Function()? extraGradingProviders;
  final String Function()? backendBaseUrlProvider;
  final String Function()? backendTokenProvider;
  final http.Client? httpClient;
  final XfIseClient _ise = XfIseClient();
  final XfIatClient _iat = XfIatClient();
  final XfSparkGrader _spark = XfSparkGrader();

  CelstEvaluator(
    this.keyPool, {
    this.openAiClientProvider,
    this.sparkGraderProvider,
    this.extraGradingProviders,
    this.backendBaseUrlProvider,
    this.backendTokenProvider,
    this.httpClient,
  });

  /// Batch uploads and evaluates ALL recordings collected during one full CELST exam sitting
  /// or a single-section training session.
  Future<ExamRecord> evaluateFullExamBatch({
    required CelstPaper paper,
    required ExamRecordingBundle bundle,
    required String candidateNo,
    required int elapsedMs,
    ExamSection section = ExamSection.full,
    void Function(int completed, int total, String stageLabel)? onProgress,
  }) async {
    final evalA = section == ExamSection.full || section == ExamSection.partA;
    final evalB = section == ExamSection.full || section == ExamSection.partB;
    final evalC = section == ExamSection.full || section == ExamSection.partC;
    final total = (evalA ? 1 : 0) +
        (evalB ? bundle.partBItems.length : 0) +
        (evalC ? 1 : 0);
    var done = 0;

    PartAResult partA = const PartAResult(
      score20: 0,
      accuracy: 0,
      fluency: 0,
      integrity: 0,
    );
    if (evalA) {
      onProgress?.call(done, total, '正在上传评分：Part A 模仿朗读...');
      partA = await evaluatePartA(
        partA: paper.partA,
        audio: bundle.partAAudio,
      );
      done += 1;
      onProgress?.call(done, total, 'Part A 评分完成');
    }

    final partBResults = evalB
        ? List<OpenQuestionResult?>.filled(bundle.partBItems.length, null)
        : <OpenQuestionResult?>[];
    if (evalB) {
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
    }

    OpenQuestionResult partC = const OpenQuestionResult(
      label: 'Part C 故事复述',
      prompt: '',
      transcript: '',
      score: 0,
      fullScore: 24,
    );
    if (evalC) {
      onProgress?.call(done, total, '正在上传评分：Part C 故事复述（长语音分段听写）...');
      partC = await evaluateOpenQuestion(
        label: bundle.partCItem.label,
        taskType: bundle.partCItem.taskType,
        prompt: bundle.partCItem.prompt,
        keyPoints: bundle.partCItem.keyPoints,
        fullScore: bundle.partCItem.fullScore,
        referenceAnswer: bundle.partCItem.referenceAnswer,
        audio: bundle.partCItem.audio,
      );
      done += 1;
    }
    onProgress?.call(done, total, '全部 $total 项评分完成，正在生成诊断成绩单');

    final record = ExamRecord(
      id: 'exam-${DateTime.now().millisecondsSinceEpoch}',
      section: section,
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
    await GlyphGuard.ensureExamRecord(record);
    return record;
  }

  String get _backendBaseUrl {
    final raw = (backendBaseUrlProvider?.call() ??
            const String.fromEnvironment('AI_API_BASE_URL'))
        .trim();
    return raw.replaceAll(RegExp(r'/+$'), '');
  }

  String get _backendToken => (backendTokenProvider?.call() ??
          const String.fromEnvironment('AI_API_TOKEN'))
      .trim();

  Future<Map<String, dynamic>> _postBackendJson(
    String path,
    Map<String, dynamic> body, {
    Duration timeout = const Duration(seconds: 50),
  }) async {
    final base = _backendBaseUrl;
    final token = _backendToken;
    final uri = Uri.parse('$base$path');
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
            body: jsonEncode(body),
          )
          .timeout(timeout);
      final bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
      if (resp.statusCode != 200) {
        throw StateError('HTTP ${resp.statusCode}: $bodyText');
      }
      final decoded = jsonDecode(bodyText);
      if (decoded is! Map<String, dynamic>) {
        throw StateError('后端返回格式异常');
      }
      return decoded;
    } finally {
      if (ownedClient) {
        client.close();
      }
    }
  }

  Future<PartAResult> _evaluatePartAViaBackend({
    required PartAData partA,
    required RecordedAudio audio,
  }) async {
    final firstPrepared = normalizePcmWithOffset(
      audio.pcmBytes,
      trimSilence: false,
    );
    final respJson = await _postBackendJson(
      '/api/xf/ise',
      {
        'text': partA.text,
        'category': 'read_chapter',
        'pcm_b64': base64Encode(firstPrepared.bytes),
      },
      timeout: const Duration(seconds: 45),
    );
    final xml = respJson['xml']?.toString() ?? '';
    if (xml.trim().isEmpty) {
      throw StateError('后端未返回讯飞 ISE XML');
    }
    var res = parseIseXmlResult(
      xml,
      fullScore: partA.fullScore,
      recordingWav: audio.wavBytes,
      frameOffset: firstPrepared.leadingTrimFrames,
    );
    if ((res.exceptInfo == 28689 || res.exceptInfo == 28673) &&
        computePcmPeak(audio.pcmBytes) >= 400) {
      final boosted = normalizePcmWithOffset(
        audio.pcmBytes,
        targetPeak: 26000,
        maxBoost: 6.0,
        trimSilence: true,
      );
      try {
        final retryJson = await _postBackendJson(
          '/api/xf/ise',
          {
            'text': partA.text,
            'category': 'read_chapter',
            'pcm_b64': base64Encode(boosted.bytes),
          },
          timeout: const Duration(seconds: 45),
        );
        final retryXml = retryJson['xml']?.toString() ?? '';
        if (retryXml.trim().isNotEmpty) {
          final retried = parseIseXmlResult(
            retryXml,
            fullScore: partA.fullScore,
            recordingWav: audio.wavBytes,
            frameOffset: boosted.leadingTrimFrames,
          );
          if (retried.score20 > res.score20 ||
              (retried.exceptInfo == 0 && res.exceptInfo != 0)) {
            res = retried;
          }
        }
      } catch (_) {}
    }
    return res;
  }

  Future<String> _transcribeViaBackend(Uint8List pcmBytes) async {
    final prepared = normalizePcmWithOffset(pcmBytes, trimSilence: false);
    final firstJson = await _postBackendJson(
      '/api/xf/iat',
      {'pcm_b64': base64Encode(prepared.bytes)},
      timeout: const Duration(seconds: 60),
    );
    var transcript = firstJson['transcript']?.toString() ?? '';
    if (!hasMeaningfulTranscript(transcript) && computePcmPeak(pcmBytes) >= 400) {
      final boosted = normalizePcmWithOffset(
        pcmBytes,
        targetPeak: 26000,
        maxBoost: 6.0,
        trimSilence: true,
      );
      try {
        final retryJson = await _postBackendJson(
          '/api/xf/iat',
          {'pcm_b64': base64Encode(boosted.bytes)},
          timeout: const Duration(seconds: 60),
        );
        transcript = retryJson['transcript']?.toString() ?? transcript;
      } catch (_) {}
    }
    return transcript;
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

    Object? backendErr;
    if (_backendBaseUrl.isNotEmpty) {
      try {
        return await _evaluatePartAViaBackend(partA: partA, audio: audio);
      } catch (e) {
        backendErr = _sanitizeGradeError(e, _backendToken);
        if (!keyPool.hasKeys) {
          return _demoPartA(
            partA,
            audio,
            note: '语音评测代理失败（$backendErr），已暂存本地录音，可点击「重新上传评分」重试',
            hasError: true,
          );
        }
      }
    }

    if (!keyPool.hasKeys) {
      return _demoPartA(
        partA,
        audio,
        note: '当前为本地演示评分模式（配置 AI_API_BASE_URL 后端代理或本地讯飞 Key 后自动启用真实评测）',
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
          trimSilence: false,
          frameOffset: 0,
        ),
      );
      if ((res.exceptInfo == 28689 || res.exceptInfo == 28673) &&
          computePcmPeak(audio.pcmBytes) >= 400) {
        final boosted = normalizePcmWithOffset(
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
              pcmBytes: boosted.bytes,
              fullScore: partA.fullScore,
              recordingWav: audio.wavBytes,
              trimSilence: false,
              frameOffset: boosted.leadingTrimFrames,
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

  /// Grades an open-ended transcript with strict production proxy-first priority:
  /// 1) Server proxy `POST <backendBaseUrl>/api/grade-open` (Spark single pipeline today; multi-AI weighted ensemble ready)
  /// 2) Local iFlytek Xingchen MaaS `spark-x2.6-4b` HTTP (`XfSparkGrader`) — dev/test only when no backend URL is set
  /// 3) Optional local OpenAI-compatible / extensible [AiLlmProvider] channel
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

    // 1) Production backend proxy FIRST (keeps all API secrets strictly on VPS)
    final backendBase = _backendBaseUrl;
    if (backendBase.isNotEmpty) {
      final token = _backendToken;
      try {
        final uri = Uri.parse('$backendBase/api/grade-open');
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
              .timeout(const Duration(seconds: 50));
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
        } finally {
          if (ownedClient) {
            client.close();
          }
        }
      } catch (e) {
        gradeErrors.add('判分后端: ${_sanitizeGradeError(e, token)}');
      }
    }

    // 2) Local iFlytek Xingchen MaaS spark-x2.6-4b HTTP (dev / fallback)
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

    // 3) Optional OpenAI-compatible model / extensible grading channel (strictly after Spark)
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
        }
      }
    }

    // 4) Future extensible multi-AI grading providers (openGrading capability)
    if (grade == null) {
      final extraRegistry = AiProviderRegistry(
        extraGradingProviders?.call() ?? const [],
      );
      for (final provider in extraRegistry.allFor(AiCapability.openGrading)) {
        try {
          grade = await provider.gradeOpenAnswer(
            taskType: taskType,
            prompt: prompt,
            studentTranscript: studentTranscript,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
          );
          break;
        } catch (e) {
          gradeErrors.add(
            '${provider.displayName}: ${_sanitizeGradeError(e, '')}',
          );
        }
      }
    }

    if (grade == null) {
      if (gradeErrors.isEmpty) {
        throw StateError(
          '未配置开放题判分服务（请通过后端 AI_API_BASE_URL 代理判分）',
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
    if (_backendBaseUrl.isEmpty && !keyPool.hasKeys) {
      return _demoOpen(
        label: label,
        prompt: prompt,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
        audio: audio,
        note: '演示评分模式：配置 AI_API_BASE_URL 后端代理或填入讯飞 Key 后自动启用真实听写与评分',
        hasError: false,
      );
    }

    String? transcript;
    Object? lastIatErr;

    if (_backendBaseUrl.isNotEmpty) {
      try {
        transcript = await _transcribeViaBackend(audio.pcmBytes);
      } catch (e) {
        lastIatErr = _sanitizeGradeError(e, _backendToken);
        if (!keyPool.hasKeys) {
          return _demoOpen(
            label: label,
            prompt: prompt,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
            audio: audio,
            note: '语音听写代理失败（$lastIatErr），录音已保留，可点击「重新上传评分」重试',
            hasError: true,
          );
        }
      }
    }

    if (transcript == null) {
      try {
        var localTranscript = await keyPool.runWithFailover(
          (cred) => _iat.transcribeLongEnglish(cred: cred, pcmBytes: audio.pcmBytes),
        );
        if (!hasMeaningfulTranscript(localTranscript) && computePcmPeak(audio.pcmBytes) >= 400) {
          final boostedPcm = normalizePcmForSpeechEval(
            audio.pcmBytes,
            targetPeak: 26000,
            maxBoost: 6.0,
            trimSilence: true,
          );
          try {
            localTranscript = await keyPool.runWithFailover(
              (cred) => _iat.transcribeLongEnglish(cred: cred, pcmBytes: boostedPcm),
            );
          } catch (_) {}
        }
        transcript = localTranscript;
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
    }

    final finalTranscript = transcript;
    if (!hasMeaningfulTranscript(finalTranscript)) {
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
        studentTranscript: finalTranscript,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
      );

      return OpenQuestionResult(
        label: label,
        prompt: prompt,
        transcript: finalTranscript,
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
        transcript: finalTranscript,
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
