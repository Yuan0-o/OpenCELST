import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../ai/ai_provider_channel.dart';
import '../ai/assistant_service.dart';
import '../ai/base_model_settings.dart';
import '../ai/openai_compat_client.dart';
import '../audio/dual_track_recorder.dart';
import '../audio/pcm_wav_utils.dart';
import '../auth/auth_http_client.dart';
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
/// 3) Always reports honest errors with preserved local recordings when grading services are unavailable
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
  final String? Function()? authTokenProvider;
  final http.Client? httpClient;
  final Duration Function(int attempt, Duration suggested)? retryDelayProvider;
  final bool preferDirectByok;
  final XfIseClient _ise;
  final XfIatClient _iat;
  final XfSparkGrader _spark = XfSparkGrader();
  Duration _clockOffset = Duration.zero;

  CelstEvaluator(
    this.keyPool, {
    this.openAiClientProvider,
    this.sparkGraderProvider,
    this.extraGradingProviders,
    this.backendBaseUrlProvider,
    this.backendTokenProvider,
    this.authTokenProvider,
    this.httpClient,
    this.retryDelayProvider,
    bool? preferDirectByok,
    XfIseClient? iseClient,
    XfIatClient? iatClient,
  })  : preferDirectByok = preferDirectByok ?? (httpClient == null),
        _ise = iseClient ?? const XfIseClient(),
        _iat = iatClient ?? const XfIatClient();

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
      paperSourceType: paper.sourceType,
      paperSourceLabel: paper.sourceLabel,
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

  String? get _activeAuthToken {
    if (kIsWeb) return null;
    final tok = authTokenProvider?.call()?.trim();
    return (tok != null && tok.isNotEmpty) ? tok : null;
  }

  Duration _parseRetryAfterDelay(String? headerValue, int attempt) {
    final defaults = const [
      Duration(seconds: 2),
      Duration(seconds: 3),
      Duration(seconds: 5),
    ];
    var suggested =
        defaults[(attempt - 1).clamp(0, defaults.length - 1)];
    final raw = (headerValue ?? '').trim();
    final secs = int.tryParse(raw);
    if (secs != null && secs > 0) {
      suggested = Duration(seconds: secs.clamp(1, 8));
    }
    return retryDelayProvider?.call(attempt, suggested) ?? suggested;
  }

  Future<Map<String, dynamic>> _postBackendJson(
    String path,
    Map<String, dynamic> body, {
    Duration timeout = const Duration(seconds: 50),
  }) async {
    final base = _backendBaseUrl;
    final token = _backendToken;
    final authTok = _activeAuthToken;
    final uri = Uri.parse('$base$path');
    final ownedClient = httpClient == null;
    final client = httpClient ?? createAuthHttpClient();
    const maxAttempts = 4;
    try {
      for (var attempt = 1; attempt <= maxAttempts; attempt++) {
        final resp = await client
            .post(
              uri,
              headers: {
                'Content-Type': 'application/json',
                if (token.isNotEmpty) 'X-Access-Token': token,
                if (authTok != null) 'Authorization': 'Bearer $authTok',
              },
              body: jsonEncode(body),
            )
            .timeout(timeout);
        if (resp.statusCode == 429) {
          if (attempt < maxAttempts) {
            final delay = _parseRetryAfterDelay(
              resp.headers['retry-after'],
              attempt,
            );
            if (delay > Duration.zero) {
              await Future<void>.delayed(delay);
            }
            continue;
          }
          throw StateError('HTTP 429: 评分队列繁忙，请稍后重试');
        }
        final bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
        if (resp.statusCode != 200) {
          throw StateError('HTTP ${resp.statusCode}: $bodyText');
        }
        final decoded = jsonDecode(bodyText);
        if (decoded is! Map<String, dynamic>) {
          throw StateError('后端返回格式异常');
        }
        return decoded;
      }
      throw StateError('HTTP 429: 评分队列繁忙，请稍后重试');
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
    if (res.isRejected && res.exceptInfo == 28676) {
      try {
        final fallbackJson = await _postBackendJson(
          '/api/xf/ise',
          {
            'text': partA.text,
            'category': 'read_sentence',
            'pcm_b64': base64Encode(firstPrepared.bytes),
          },
          timeout: const Duration(seconds: 45),
        );
        final fallbackXml = fallbackJson['xml']?.toString() ?? '';
        if (fallbackXml.trim().isNotEmpty) {
          final fallbackRes = parseIseXmlResult(
            fallbackXml,
            fullScore: partA.fullScore,
            recordingWav: audio.wavBytes,
            frameOffset: firstPrepared.leadingTrimFrames,
          );
          if (!fallbackRes.isRejected &&
              fallbackRes.exceptInfo == 0 &&
              fallbackRes.score20 > 0) {
            res = fallbackRes;
          }
        }
      } catch (_) {}
    }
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

  bool _isRetryableBackendSegmentError(Object error) {
    if (error is TimeoutException || error is http.ClientException) return true;
    final msg = error.toString();
    if (msg.contains('SocketException') ||
        msg.contains('HandshakeException') ||
        msg.contains('Connection closed') ||
        msg.contains('Connection reset')) {
      return true;
    }
    final m = RegExp(r'HTTP (\d{3}):').firstMatch(msg);
    if (m != null) {
      final code = int.tryParse(m.group(1)!) ?? 0;
      // HTTP 429 is already retried up to 4 times inside _postBackendJson.
      return code == 408 || (code >= 500 && code != 501);
    }
    return false;
  }

  Future<String> _transcribeBackendSegment(Uint8List segBytes) async {
    final payload = {'pcm_b64': base64Encode(segBytes)};
    const segTimeout = Duration(seconds: 90);
    for (var attempt = 1; attempt <= 2; attempt++) {
      try {
        final respJson = await _postBackendJson(
          '/api/xf/iat',
          payload,
          timeout: segTimeout,
        );
        return respJson['transcript']?.toString() ?? '';
      } catch (e) {
        if (attempt < 2 && _isRetryableBackendSegmentError(e)) {
          final delay = retryDelayProvider?.call(
                attempt,
                const Duration(milliseconds: 500),
              ) ??
              const Duration(milliseconds: 500);
          if (delay > Duration.zero) {
            await Future<void>.delayed(delay);
          }
          continue;
        }
        rethrow;
      }
    }
    throw StateError('语音听写分段请求失败');
  }

  Future<String> _transcribeViaBackend(Uint8List pcmBytes) async {
    final prepared = normalizePcmWithOffset(pcmBytes, trimSilence: false);
    final segments = splitPcmBySilence(
      prepared.bytes,
      minChunkSec: 30,
      maxChunkSec: 45,
    );
    final pieces = <String>[];
    for (final seg in segments) {
      final piece = (await _transcribeBackendSegment(seg)).trim();
      if (piece.isNotEmpty) {
        pieces.add(piece);
      }
    }
    var transcript = pieces.join(' ').trim();
    if (!hasMeaningfulTranscript(transcript) && computePcmPeak(pcmBytes) >= 400) {
      final rawSegments = segments.length == 1
          ? [pcmBytes]
          : splitPcmBySilence(pcmBytes, minChunkSec: 30, maxChunkSec: 45);
      final boostedPieces = <String>[];
      for (final rawSeg in rawSegments) {
        if (computePcmPeak(rawSeg) < 200) continue;
        final boosted = normalizePcmWithOffset(
          rawSeg,
          targetPeak: 26000,
          maxBoost: 6.0,
          trimSilence: true,
        );
        try {
          final piece = (await _transcribeBackendSegment(boosted.bytes)).trim();
          if (piece.isNotEmpty) {
            boostedPieces.add(piece);
          }
        } catch (_) {}
      }
      if (boostedPieces.isNotEmpty) {
        transcript = boostedPieces.join(' ').trim();
      }
    }
    return transcript;
  }

  Future<Duration?> _calibrateClockOffsetFromBackend() async {
    final base = _backendBaseUrl;
    if (base.isEmpty) return null;
    final ownedClient = httpClient == null;
    final client = httpClient ?? createAuthHttpClient();
    try {
      final resp = await client
          .get(Uri.parse('$base/health'))
          .timeout(const Duration(seconds: 5));
      DateTime? serverUtc;
      try {
        final decoded =
            jsonDecode(utf8.decode(resp.bodyBytes, allowMalformed: true));
        if (decoded is Map<String, dynamic>) {
          final ts = decoded['server_utc_ts'];
          if (ts is num && ts > 0) {
            serverUtc = DateTime.fromMillisecondsSinceEpoch(
              (ts * 1000).round(),
              isUtc: true,
            );
          }
        }
      } catch (_) {}
      if (serverUtc == null) {
        final dateHdr = resp.headers['date'];
        if (dateHdr != null && dateHdr.trim().isNotEmpty) {
          serverUtc = parseHttpDate(dateHdr.trim()).toUtc();
        }
      }
      if (serverUtc == null) return null;
      _clockOffset = serverUtc.difference(DateTime.now().toUtc());
      return _clockOffset;
    } catch (_) {
      return null;
    } finally {
      if (ownedClient) {
        client.close();
      }
    }
  }

  Future<PartAResult> _evaluatePartADirect({
    required PartAData partA,
    required RecordedAudio audio,
  }) async {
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
        clockOffset: _clockOffset,
        onClockCalibrationNeeded: _calibrateClockOffsetFromBackend,
      ),
    );
    if (res.isRejected && res.exceptInfo == 28676) {
      try {
        final retried = await keyPool.runWithFailover(
          (cred) => _ise.evaluateReadAloud(
            cred: cred,
            category: 'read_sentence',
            text: partA.text,
            pcmBytes: audio.pcmBytes,
            fullScore: partA.fullScore,
            recordingWav: audio.wavBytes,
            trimSilence: false,
            frameOffset: 0,
            clockOffset: _clockOffset,
            onClockCalibrationNeeded: _calibrateClockOffsetFromBackend,
          ),
        );
        if (!retried.isRejected &&
            retried.exceptInfo == 0 &&
            retried.score20 > 0) {
          res = retried;
        }
      } catch (_) {}
    }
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
            clockOffset: _clockOffset,
            onClockCalibrationNeeded: _calibrateClockOffsetFromBackend,
          ),
        );
        if (retried.score20 > res.score20 ||
            (retried.exceptInfo == 0 && res.exceptInfo != 0)) {
          res = retried;
        }
      } catch (_) {}
    }
    return res;
  }

  Future<String> _transcribeDirect(Uint8List pcmBytes) async {
    var localTranscript = await keyPool.runWithFailover(
      (cred) => _iat.transcribeLongEnglish(
        cred: cred,
        pcmBytes: pcmBytes,
        clockOffset: _clockOffset,
        onClockCalibrationNeeded: _calibrateClockOffsetFromBackend,
      ),
    );
    if (!hasMeaningfulTranscript(localTranscript) &&
        computePcmPeak(pcmBytes) >= 400) {
      final boostedPcm = normalizePcmForSpeechEval(
        pcmBytes,
        targetPeak: 26000,
        maxBoost: 6.0,
        trimSilence: true,
      );
      try {
        localTranscript = await keyPool.runWithFailover(
          (cred) => _iat.transcribeLongEnglish(
            cred: cred,
            pcmBytes: boostedPcm,
            clockOffset: _clockOffset,
            onClockCalibrationNeeded: _calibrateClockOffsetFromBackend,
          ),
        );
      } catch (_) {}
    }
    return localTranscript;
  }

  Future<PartAResult> evaluatePartA({
    required PartAData partA,
    required RecordedAudio audio,
  }) async {
    final rawPeak = computePcmPeak(audio.pcmBytes);
    final normalizedCheckPcm = rawPeak >= 120
        ? normalizePcmWithOffset(audio.pcmBytes, trimSilence: false).bytes
        : audio.pcmBytes;
    if (audio.pcmBytes.isEmpty ||
        isPcmEffectivelySilent(audio.pcmBytes) ||
        (!hasAudibleSpeech(audio.pcmBytes) &&
            !hasAudibleSpeech(normalizedCheckPcm))) {
      return PartAResult(
        score20: 0.0,
        accuracy: 0.0,
        fluency: 0.0,
        integrity: 0.0,
        isRejected: true,
        exceptInfo: 28689,
        statusNote: describeExceptInfo(28689),
        hasError: true,
        words: const [],
        recordingWav: audio.wavBytes,
      );
    }

    if (!keyPool.hasKeys && _backendBaseUrl.isEmpty) {
      return _failedPartA(
        audio,
        note: '未连接到语音评测服务，录音已暂存本地，请检查网络或评测服务配置后点击「重新上传评分」',
      );
    }

    // 1) VPS proxy FIRST (keeps all iFlytek keys strictly on VPS with bounded concurrency)
    Object? backendErr;
    if (_backendBaseUrl.isNotEmpty) {
      try {
        return await _evaluatePartAViaBackend(partA: partA, audio: audio);
      } catch (e) {
        backendErr = _sanitizeGradeError(e, _backendToken);
        if (!keyPool.hasKeys) {
          return _failedPartA(
            audio,
            note: '语音评测代理失败（$backendErr），已暂存本地录音，可点击「重新上传评分」重试',
          );
        }
      }
    }

    // 2) Local direct fallback ONLY when self-hosted keyPool is provided
    if (keyPool.hasKeys) {
      try {
        return await _evaluatePartADirect(partA: partA, audio: audio);
      } catch (e) {
        final detail = backendErr != null
            ? '语音评测代理失败（$backendErr），本地直连备用也失败（$e）'
            : '讯飞评测失败（$e）';
        return _failedPartA(
          audio,
          note: '$detail，已暂存本地录音，可点击「重新上传评分」重试',
        );
      }
    }

    return _failedPartA(
      audio,
      note: '语音评测代理失败（$backendErr），已暂存本地录音，可点击「重新上传评分」重试',
    );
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
    final modelSettings = await BaseModelSettings.load();
    final custom = await AssistantCustomLlm.load();
    final hasCustomWeight = modelSettings.gradingWeights.keys
        .any((k) => BaseModelCatalog.isCustomModelId(k));
    final backendBase = _backendBaseUrl;

    // 1) Production backend proxy FIRST (supports built-in + custom LLM + weighted ensemble)
    if (backendBase.isNotEmpty) {
      final token = _backendToken;
      try {
        final decoded = await _postBackendJson(
          '/api/grade-open',
          {
            'task_type': taskType,
            'prompt': prompt,
            'student_transcript': studentTranscript,
            'key_points': keyPoints,
            'full_score': fullScore,
            'reference_answer': referenceAnswer,
            'grading_weights': modelSettings.normalizedGradingWeights,
            if (hasCustomWeight &&
                custom.isActive &&
                custom.apiKey.trim().isNotEmpty)
              'custom_llm': {
                'protocol': custom.protocol,
                'base_url': custom.baseUrl.trim(),
                'api_key': custom.apiKey.trim(),
              },
          },
          timeout: const Duration(seconds: 50),
        );
        grade = parseSparkGradeJson(
          jsonEncode(decoded),
          fullScore: fullScore,
          keyPoints: keyPoints,
          throwOnInvalid: true,
        );
      } catch (e) {
        gradeErrors.add('判分后端: ${_sanitizeGradeError(e, token)}');
      }
    }

    // 1b) Direct client-side BYOK fallback when backend is absent (dev / offline)
    if (grade == null &&
        backendBase.isEmpty &&
        preferDirectByok &&
        custom.isActive &&
        custom.protocol.trim().toLowerCase() == 'openai' &&
        custom.apiKey.trim().isNotEmpty &&
        hasCustomWeight) {
      try {
        final customKey = modelSettings.gradingWeights.keys.firstWhere(
          (k) => BaseModelCatalog.isCustomModelId(k),
        );
        final byokClient = OpenAiCompatClient(
          id: 'custom_byok',
          baseUrl: custom.baseUrl.trim(),
          apiKey: custom.apiKey.trim(),
          model: BaseModelCatalog.extractCustomModelName(customKey),
        );
        grade = await byokClient.gradeOpenAnswer(
          taskType: taskType,
          prompt: prompt,
          studentTranscript: studentTranscript,
          keyPoints: keyPoints,
          fullScore: fullScore,
          referenceAnswer: referenceAnswer,
        );
      } catch (e) {
        gradeErrors.add('自定义模型直连判分: ${_sanitizeGradeError(e, '')}');
      }
    }

    // 2) Local iFlytek Xingchen MaaS Spark-X2.6-4B HTTP (dev / fallback)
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
    final rawPeak = computePcmPeak(audio.pcmBytes);
    final normalizedCheckPcm = rawPeak >= 120
        ? normalizePcmWithOffset(audio.pcmBytes, trimSilence: false).bytes
        : audio.pcmBytes;
    if (audio.pcmBytes.isEmpty ||
        isPcmEffectivelySilent(audio.pcmBytes) ||
        (!hasAudibleSpeech(audio.pcmBytes) &&
            !hasAudibleSpeech(normalizedCheckPcm))) {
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
        hasError: true,
        recordingWav: audio.wavBytes,
      );
    }
    if (_backendBaseUrl.isEmpty && !keyPool.hasKeys) {
      return _failedOpen(
        label: label,
        prompt: prompt,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
        audio: audio,
        note: '未连接到语音评测服务，录音已暂存本地，请检查网络或评测服务配置后点击「重新上传评分」',
      );
    }

    String? transcript;
    Object? backendIatErr;

    // 1) VPS proxy FIRST (keeps all iFlytek keys strictly on VPS with bounded concurrency)
    if (_backendBaseUrl.isNotEmpty) {
      try {
        transcript = await _transcribeViaBackend(audio.pcmBytes);
      } catch (e) {
        backendIatErr = _sanitizeGradeError(e, _backendToken);
        if (!keyPool.hasKeys) {
          return _failedOpen(
            label: label,
            prompt: prompt,
            keyPoints: keyPoints,
            fullScore: fullScore,
            referenceAnswer: referenceAnswer,
            audio: audio,
            note: '语音听写代理失败（$backendIatErr），录音已保留，可点击「重新上传评分」重试',
          );
        }
      }
    }

    // 2) Local direct fallback ONLY when self-hosted keyPool is provided
    if (transcript == null && keyPool.hasKeys) {
      try {
        transcript = await _transcribeDirect(audio.pcmBytes);
      } catch (e) {
        final detail = backendIatErr != null
            ? '语音听写代理失败（$backendIatErr），本地直连备用也失败（$e）'
            : '上传评分失败（$e）';
        return _failedOpen(
          label: label,
          prompt: prompt,
          keyPoints: keyPoints,
          fullScore: fullScore,
          referenceAnswer: referenceAnswer,
          audio: audio,
          note: '$detail，录音已保留，可点击「重新上传评分」重试',
        );
      }
    }

    if (transcript == null) {
      return _failedOpen(
        label: label,
        prompt: prompt,
        keyPoints: keyPoints,
        fullScore: fullScore,
        referenceAnswer: referenceAnswer,
        audio: audio,
        note: '语音听写代理失败（$backendIatErr），录音已保留，可点击「重新上传评分」重试',
      );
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
        hasError: true,
        recordingWav: audio.wavBytes,
      );
    }
  }

  PartAResult _failedPartA(
    RecordedAudio audio, {
    required String note,
  }) {
    return PartAResult(
      score20: 0.0,
      accuracy: 0.0,
      fluency: 0.0,
      integrity: 0.0,
      hasError: true,
      statusNote: note,
      words: const [],
      recordingWav: audio.wavBytes,
    );
  }

  OpenQuestionResult _failedOpen({
    required String label,
    required String prompt,
    required List<String> keyPoints,
    required double fullScore,
    required String referenceAnswer,
    required RecordedAudio audio,
    required String note,
  }) {
    return OpenQuestionResult(
      label: label,
      prompt: prompt,
      transcript: '',
      score: 0.0,
      fullScore: fullScore,
      keyPointsHit: const [],
      keyPointsMissed: keyPoints,
      feedback: note,
      referenceAnswer: referenceAnswer,
      hasError: true,
      recordingWav: audio.wavBytes,
    );
  }
}
