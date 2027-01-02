import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../auth/auth_http_client.dart';
import '../auth/xf_key_pool.dart';
import '../fonts/glyph_guard.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';
import '../papers/paper_repository.dart';
import '../xfyun/xf_spark_grader.dart';
import 'ai_provider_channel.dart';
import 'assistant_service.dart';
import 'azure_tts_client.dart';
import 'base_model_settings.dart';
import 'edge_tts_client.dart';
import 'openai_compat_client.dart';
import 'web_job_exit_guard.dart';

enum ExamDifficulty {
  basic(
    'basic',
    '基础入门',
    '常用核心词汇，句式简洁清晰\n信息点直接明了，适合起步打底',
  ),
  standard(
    'standard',
    '标准实战',
    '贴合常规听说测试语速与词频\n设问节奏规范，兼顾基础与区分',
  ),
  advanced(
    'advanced',
    '进阶突破',
    '融入复合长句与同义数字干扰\n侧重细节抓取，适合强化提分',
  ),
  challenge(
    'challenge',
    '极限挑战',
    '高信息密度语篇与复杂长难句\n多重推理干扰，适合极限训练',
  );

  final String code;
  final String label;
  final String description;

  const ExamDifficulty(this.code, this.label, this.description);

  String get promptInstruction => switch (this) {
        ExamDifficulty.basic =>
          '难度要求（基础入门）：保持英语听说三部分（Part A/B/C）标准题型结构不变，优先选用常用基础高频词，句子结构简明流畅，Part B 对话与五答线索直接明了，Part C 故事脉络清晰、便于抓点复述。',
        ExamDifficulty.standard =>
          '难度要求（标准实战）：严格对标标准英语听说测试的难度、语篇长度、词频与设问逻辑，句式自然规范，兼顾基础信息提取与区分度设问。',
        ExamDifficulty.advanced =>
          '难度要求（进阶突破）：在标准英语听说题型基础上适度提高挑战性，自然融入复合长句、同义替换、数字/时间干扰信息与轻微推理设问，强化细节抓取与精准表达能力。',
        ExamDifficulty.challenge =>
          '难度要求（极限挑战）：保持英语听说三部分题型结构与规定词数不变，显著提升语篇信息密度与词汇广度，灵活运用复杂长难句、多处同义改写、数字/时间/因果多重干扰项及深层推理设问，全面考验听力辨析与口语组织上限。',
      };
}

class AiPaperConfig {
  final String apiBaseUrl;
  final String apiToken;
  final String llmBaseUrl;
  final String llmApiKey;
  final String llmModel;
  final String sparkApiKey;
  final String sparkBaseUrl;
  final String sparkModel;
  final String azureSpeechKey;
  final String azureSpeechRegion;

  const AiPaperConfig({
    this.apiBaseUrl = '',
    this.apiToken = '',
    this.llmBaseUrl = '',
    this.llmApiKey = '',
    this.llmModel = '',
    this.sparkApiKey = '',
    this.sparkBaseUrl = '',
    this.sparkModel = '',
    this.azureSpeechKey = '',
    this.azureSpeechRegion = '',
  });

  bool get hasBackendServer => apiBaseUrl.trim().isNotEmpty;
  bool get hasOpenAiCompat =>
      llmBaseUrl.trim().isNotEmpty && llmApiKey.trim().isNotEmpty;
  bool get hasSpark => sparkApiKey.trim().isNotEmpty;
  bool get hasAzureTts => azureSpeechKey.trim().isNotEmpty;
  String get effectiveLlmModel =>
      llmModel.trim().isEmpty ? 'deepseek-chat' : llmModel.trim();
  String get effectiveSparkBaseUrl => sparkBaseUrl.trim().isEmpty
      ? XfSparkGrader.defaultBaseUrl
      : sparkBaseUrl.trim();
  String get effectiveSparkModel =>
      sparkModel.trim().isEmpty ? XfSparkGrader.defaultModel : sparkModel.trim();
  String get effectiveAzureRegion =>
      azureSpeechRegion.trim().isEmpty ? 'eastasia' : azureSpeechRegion.trim();
}

enum AiStepStatus { pending, running, done, failed }

class AiGenerationStep {
  final String key;
  final String label;
  final AiStepStatus status;
  final String detail;

  const AiGenerationStep({
    required this.key,
    required this.label,
    required this.status,
    this.detail = '',
  });

  AiGenerationStep copyWith({
    AiStepStatus? status,
    String? detail,
  }) {
    return AiGenerationStep(
      key: key,
      label: label,
      status: status ?? this.status,
      detail: detail ?? this.detail,
    );
  }

  static AiStepStatus parseStatus(String? raw) => switch (raw?.trim().toLowerCase()) {
        'running' => AiStepStatus.running,
        'done' || 'succeeded' || 'completed' => AiStepStatus.done,
        'failed' || 'error' => AiStepStatus.failed,
        _ => AiStepStatus.pending,
      };
}

class AiGenerationProgress {
  final double progress;
  final String stageLabel;
  final String detail;
  final String engineLabel;
  final bool isEstimated;
  final List<AiGenerationStep> steps;
  final int elapsedSec;
  final bool failed;
  final String? errorMessage;
  final bool queued;
  final int aheadCount;
  final int queuePosition;
  final int queueTotal;

  const AiGenerationProgress({
    required this.progress,
    required this.stageLabel,
    this.detail = '',
    this.engineLabel = '',
    this.isEstimated = false,
    this.steps = const [],
    this.elapsedSec = 0,
    this.failed = false,
    this.errorMessage,
    this.queued = false,
    this.aheadCount = 0,
    this.queuePosition = 0,
    this.queueTotal = 0,
  });

  static const List<(String, String)> defaultBackendSteps = [
    ('video_clips', '抓取 Part A 视频素材'),
    ('llm_script', 'AI 命制全卷剧本'),
    ('contract_check', '校验真题结构与词数'),
    ('tts_packaging', '合成 Part B/C 考试配音'),
    ('part_a_audio', '合成 Part A 朗读与字幕时间轴'),
    ('zip_verify', '封装校验标准 .zip 题包'),
  ];

  static const List<(String, String)> partABackendSteps = [
    ('video_clips', '抓取 Part A 高清视频片段'),
    ('llm_script', 'AI 命制 Part A 朗读短文'),
    ('contract_check', '校验短文结构与词数'),
    ('part_a_audio', '合成 Part A 朗读与字幕时间轴'),
    ('zip_verify', '封装校验标准 .zip 题包'),
  ];

  static const List<(String, String)> partBBackendSteps = [
    ('llm_script', 'AI 命制 Part B 角色扮演'),
    ('contract_check', '校验对话与问答结构'),
    ('tts_packaging', '合成 Part B 全部考试配音'),
    ('zip_verify', '封装校验标准 .zip 题包'),
  ];

  static const List<(String, String)> partCBackendSteps = [
    ('llm_script', 'AI 命制 Part C 故事复述'),
    ('contract_check', '校验故事结构与词数'),
    ('tts_packaging', '合成 Part C 故事配音'),
    ('zip_verify', '封装校验标准 .zip 题包'),
  ];

  static List<(String, String)> backendStepsForSection(ExamSection section) =>
      switch (section) {
        ExamSection.partA => partABackendSteps,
        ExamSection.partB => partBBackendSteps,
        ExamSection.partC => partCBackendSteps,
        ExamSection.full => defaultBackendSteps,
      };

  static List<AiGenerationStep> buildBackendSteps({
    int activeIndex = 0,
    bool allDone = false,
    String? activeDetail,
    String? failedDetail,
    ExamSection section = ExamSection.full,
  }) {
    final stepDefs = backendStepsForSection(section);
    return List.generate(stepDefs.length, (i) {
      final (key, label) = stepDefs[i];
      if (allDone) {
        return AiGenerationStep(key: key, label: label, status: AiStepStatus.done);
      }
      if (i < activeIndex) {
        return AiGenerationStep(key: key, label: label, status: AiStepStatus.done);
      }
      if (i == activeIndex) {
        if (failedDetail != null) {
          return AiGenerationStep(
            key: key,
            label: label,
            status: AiStepStatus.failed,
            detail: failedDetail,
          );
        }
        return AiGenerationStep(
          key: key,
          label: label,
          status: AiStepStatus.running,
          detail: activeDetail ?? '',
        );
      }
      return AiGenerationStep(key: key, label: label, status: AiStepStatus.pending);
    });
  }

  factory AiGenerationProgress.initial({
    String engineLabel = '云端出卷',
    bool isEstimated = false,
    ExamSection section = ExamSection.full,
  }) {
    return AiGenerationProgress(
      progress: 0.04,
      stageLabel: section.isSectionTraining
          ? '正在初始化 ${section.shortLabel} 专项任务...'
          : '正在初始化出卷任务...',
      engineLabel: engineLabel,
      isEstimated: isEstimated,
      steps: buildBackendSteps(activeIndex: 0, section: section),
    );
  }

  factory AiGenerationProgress.fromJobJson(
    Map<String, dynamic> obj, {
    double minProgress = 0.0,
    String engineLabel = '云端实时进度',
    ExamSection section = ExamSection.full,
  }) {
    final rawSection = obj['section']?.toString();
    final effectiveSection = (rawSection != null && rawSection.trim().isNotEmpty)
        ? ExamSection.fromCode(rawSection)
        : section;
    final rawSteps = obj['steps'];
    final steps = <AiGenerationStep>[];
    if (rawSteps is List) {
      for (final item in rawSteps) {
        if (item is Map<String, dynamic>) {
          steps.add(
            AiGenerationStep(
              key: (item['key'] ?? '').toString(),
              label: (item['label'] ?? '').toString(),
              status: AiGenerationStep.parseStatus(item['status']?.toString()),
              detail: (item['detail'] ?? '').toString(),
            ),
          );
        }
      }
    }
    final status = (obj['status'] ?? '').toString().toLowerCase();
    final failed = status == 'failed';
    final succeeded = status == 'succeeded';
    final isQueued = status == 'queued' || obj['queued'] == true;
    final aheadCount = (obj['ahead_count'] is num)
        ? (obj['ahead_count'] as num).toInt().clamp(0, 9999)
        : 0;
    final queuePosition = (obj['queue_position'] is num)
        ? (obj['queue_position'] as num).toInt().clamp(0, 9999)
        : 0;
    final queueTotal = (obj['queue_total'] is num)
        ? (obj['queue_total'] as num).toInt().clamp(0, 9999)
        : 0;
    final rawPct = (obj['progress'] is num)
        ? ((obj['progress'] as num).toDouble() / 100.0)
        : 0.0;
    final clamped = succeeded
        ? 1.0
        : max(minProgress, isQueued ? 0.03 : rawPct.clamp(0.0, 0.98));
    final message = (obj['message'] ?? '').toString().trim();
    final currentKey = (obj['current_step'] ?? '').toString();
    String stageLabel = effectiveSection.isSectionTraining
        ? '正在生成 ${effectiveSection.shortLabel} 专项...'
        : '正在生成模拟卷...';
    if (failed) {
      stageLabel = '生成失败';
    } else if (succeeded) {
      stageLabel = effectiveSection.isSectionTraining
          ? '${effectiveSection.shortLabel} 专项已就绪'
          : '模拟卷已就绪';
    } else if (isQueued) {
      stageLabel = aheadCount > 0 ? '排队等待中 · 前方 $aheadCount 人' : '排队中 · 即将开始';
    } else if (steps.isNotEmpty) {
      final running = steps.where((s) => s.key == currentKey || s.status == AiStepStatus.running);
      if (running.isNotEmpty) {
        stageLabel = running.first.label;
      }
    }
    final elapsed = obj['elapsed_sec'] is num ? (obj['elapsed_sec'] as num).round() : 0;
    final err = obj['error']?.toString();
    return AiGenerationProgress(
      progress: clamped,
      stageLabel: stageLabel,
      detail: message,
      engineLabel: engineLabel,
      isEstimated: false,
      steps: steps.isEmpty
          ? buildBackendSteps(activeIndex: 0, section: effectiveSection)
          : steps,
      elapsedSec: elapsed,
      failed: failed,
      errorMessage: err != null && err.trim().isNotEmpty ? err.trim() : null,
      queued: isQueued,
      aheadCount: aheadCount,
      queuePosition: queuePosition,
      queueTotal: queueTotal,
    );
  }

  AiGenerationProgress copyWith({
    double? progress,
    String? stageLabel,
    String? detail,
    String? engineLabel,
    bool? isEstimated,
    List<AiGenerationStep>? steps,
    int? elapsedSec,
    bool? failed,
    String? errorMessage,
    bool? queued,
    int? aheadCount,
    int? queuePosition,
    int? queueTotal,
  }) {
    return AiGenerationProgress(
      progress: progress ?? this.progress,
      stageLabel: stageLabel ?? this.stageLabel,
      detail: detail ?? this.detail,
      engineLabel: engineLabel ?? this.engineLabel,
      isEstimated: isEstimated ?? this.isEstimated,
      steps: steps ?? this.steps,
      elapsedSec: elapsedSec ?? this.elapsedSec,
      failed: failed ?? this.failed,
      errorMessage: errorMessage ?? this.errorMessage,
      queued: queued ?? this.queued,
      aheadCount: aheadCount ?? this.aheadCount,
      queuePosition: queuePosition ?? this.queuePosition,
      queueTotal: queueTotal ?? this.queueTotal,
    );
  }
}

/// Thrown when the user cancels an in-flight AI paper generation request.
class AiGenerationCancelledException implements Exception {
  final String message;

  const AiGenerationCancelledException([this.message = '已取消生成试卷']);

  @override
  String toString() => message;
}

/// Thrown when the backend rejects AI paper generation due to Pro / quota rules.
class AiProRequiredException implements Exception {
  final String message;
  final String? code;

  const AiProRequiredException(this.message, {this.code});

  @override
  String toString() => message;
}

/// Thrown when the account already has an active paper generation job running on another device/session.
class ActivePaperJobExistsException implements Exception {
  final String message;
  final Map<String, dynamic>? activeJob;

  const ActivePaperJobExistsException(this.message, {this.activeJob});

  @override
  String toString() => message;
}

/// Cooperative cancellation token for [AiPaperService.generatePaper].
class AiGenerationCancelToken {
  bool _cancelled = false;
  bool _detached = false;
  String? _backendJobId;
  void Function(String jobId)? _onBackendJobId;
  final List<void Function()> _listeners = [];

  bool get isCancelled => _cancelled;

  /// True when the caller detached to let the server job keep running in the
  /// background without posting `/cancel`.
  bool get isDetached => _detached;

  String? get backendJobId => _backendJobId;

  void setBackendJobId(String jobId) {
    final trimmed = jobId.trim();
    if (trimmed.isEmpty || _backendJobId == trimmed) return;
    _backendJobId = trimmed;
    _onBackendJobId?.call(trimmed);
  }

  void onBackendJobId(void Function(String jobId)? listener) {
    _onBackendJobId = listener;
    final current = _backendJobId;
    if (listener != null && current != null && current.isNotEmpty) {
      listener(current);
    }
  }

  void addListener(void Function() listener) {
    if (_cancelled) {
      listener();
      return;
    }
    _listeners.add(listener);
  }

  void removeListener(void Function() listener) {
    _listeners.remove(listener);
  }

  /// Detaches the local foreground listener so the dialog can close while the
  /// cloud job keeps running until completion or explicit cancellation.
  void detach() {
    if (_detached || _cancelled) return;
    _detached = true;
    _cancelled = true;
    final snapshot = List<void Function()>.from(_listeners);
    _listeners.clear();
    for (final listener in snapshot) {
      try {
        listener();
      } catch (_) {}
    }
  }

  void cancel() {
    if (_cancelled) return;
    _cancelled = true;
    final snapshot = List<void Function()>.from(_listeners);
    _listeners.clear();
    for (final listener in snapshot) {
      try {
        listener();
      } catch (_) {}
    }
  }

  void throwIfCancelled() {
    if (_cancelled) {
      throw const AiGenerationCancelledException();
    }
  }
}

/// Unified one-click AI paper generator (single-AI execution) supporting:
/// 1) Los Angeles VPS backend (`api.opencelst.cv`) returning full .zip with 11 real edge-tts MP3s
/// 2) Embedded iFlytek Xingchen MaaS Spark-X2.6-4B HTTP API (`SPARK_API_KEY`)
/// 3) Optional extensible OpenAI-compatible / custom [AiLlmProvider] channel
class AiPaperService {
  static const String defaultApiBaseUrl = 'https://api.opencelst.cv';
  static const String _envBaseUrl = String.fromEnvironment('AI_API_BASE_URL');
  static const String _envToken = String.fromEnvironment('AI_API_TOKEN');

  /// Runtime fallback so `--dart-define=AI_API_BASE_URL=""` (empty GitHub Secret)
  /// still routes to [defaultApiBaseUrl] instead of disabling the backend.
  static String get resolvedDefaultApiBaseUrl {
    final env = _envBaseUrl.trim();
    return env.isNotEmpty ? env : defaultApiBaseUrl;
  }

  static const String _prefsKey = 'opencelst_ai_paper_cfg_v1';
  static const String _clientIdPrefsKey = 'opencelst_ai_client_id_v1';
  static const String _activeJobPrefsKey = 'opencelst_ai_active_job_v1';

  static const Duration defaultBackendJobTimeout = Duration(seconds: 360);

  final XfKeyPool keyPool;
  final XfSparkGrader Function(AiPaperConfig cfg)? sparkGraderFactory;
  final List<AiLlmProvider> Function()? extraProvidersFactory;
  final http.Client? httpClient;
  final Duration pollInterval;
  final Duration backendJobTimeout;
  final bool preferClientSidePackaging;
  final EdgeTtsClient? edgeTtsClient;
  String? Function()? _authTokenProvider;
  String? _cachedClientId;
  AiPaperConfig _config = AiPaperConfig(
    apiBaseUrl: resolvedDefaultApiBaseUrl,
    apiToken: _envToken.trim(),
    llmBaseUrl: OpenAiCompatClient.envBaseUrl,
    llmApiKey: OpenAiCompatClient.envApiKey,
    llmModel: OpenAiCompatClient.envModel,
    sparkApiKey: XfSparkGrader.envApiKey,
    sparkBaseUrl: XfSparkGrader.envBaseUrl,
    sparkModel: XfSparkGrader.envModel,
    azureSpeechKey: AzureTtsClient.envKey.trim(),
    azureSpeechRegion: AzureTtsClient.envRegion.trim(),
  );

  AiPaperService(
    this.keyPool, {
    this.sparkGraderFactory,
    this.extraProvidersFactory,
    this.httpClient,
    this.pollInterval = const Duration(milliseconds: 900),
    this.backendJobTimeout = defaultBackendJobTimeout,
    bool? preferClientSidePackaging,
    this.edgeTtsClient,
    String? Function()? authTokenProvider,
  })  : preferClientSidePackaging = preferClientSidePackaging ?? false,
        _authTokenProvider = authTokenProvider;

  Future<void> Function({String? message, String? code})? _onUnauthorized;

  void setAuthTokenProvider(String? Function()? provider) {
    _authTokenProvider = provider;
  }

  void setUnauthorizedHandler(
    Future<void> Function({String? message, String? code})? handler,
  ) {
    _onUnauthorized = handler;
  }

  void _notifyIfUnauthorized(http.Response resp) {
    if (resp.statusCode != 401 || _onUnauthorized == null) return;
    String? msg;
    String? code;
    try {
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes, allowMalformed: true));
      if (decoded is Map) {
        final rawErr = (decoded['error'] ?? decoded['detail'] ?? '').toString().trim();
        if (rawErr.isNotEmpty) msg = rawErr;
        final rawCode = (decoded['code'] ?? '').toString().trim();
        if (rawCode.isNotEmpty) code = rawCode;
      }
    } catch (_) {}
    unawaited(_onUnauthorized!(message: msg, code: code));
  }

  String? get _activeAuthToken {
    if (kIsWeb) return null;
    final tok = _authTokenProvider?.call()?.trim();
    return (tok != null && tok.isNotEmpty) ? tok : null;
  }

  Future<String> _getOrCreateClientId() async {
    final cached = _cachedClientId;
    if (cached != null && cached.isNotEmpty) return cached;
    try {
      final prefs = await SharedPreferences.getInstance();
      final existing = (prefs.getString(_clientIdPrefsKey) ?? '').trim();
      if (existing.isNotEmpty) {
        _cachedClientId = existing;
        return existing;
      }
      final generated =
          'cli-${DateTime.now().millisecondsSinceEpoch}-${_rng.nextInt(0x1000000).toRadixString(16).padLeft(6, '0')}';
      await prefs.setString(_clientIdPrefsKey, generated);
      _cachedClientId = generated;
      return generated;
    } catch (_) {
      final fallback =
          'cli-${DateTime.now().millisecondsSinceEpoch}-${_rng.nextInt(0x10000).toRadixString(16)}';
      _cachedClientId = fallback;
      return fallback;
    }
  }

  Future<void> _saveActiveJobRef(String jobId) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_activeJobPrefsKey, jobId);
    } catch (_) {}
  }

  Future<void> _clearActiveJobRef({String? onlyJobId}) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (onlyJobId != null) {
        final cur = prefs.getString(_activeJobPrefsKey);
        if (cur != onlyJobId) return;
      }
      await prefs.remove(_activeJobPrefsKey);
    } catch (_) {}
  }

  /// Background-continue mode: never auto-cancel active cloud generation jobs
  /// when the user reopens the app or refreshes the tab. Only explicit Cancel
  /// aborts a server job.
  Future<void> cancelOrphanedJobIfAny() async {
    return;
  }

  /// Queries `GET /api/generate-paper/jobs` for the current user's active or
  /// recently completed/failed background paper generation jobs.
  /// Returns `null` on transient network/server errors so callers can preserve
  /// their existing job list instead of flickering/clearing the progress bar.
  Future<List<Map<String, dynamic>>?> listUserJobs() async {
    if (!_config.hasBackendServer) return const [];
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final headers = <String, String>{
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (_activeAuthToken != null) 'Authorization': 'Bearer $_activeAuthToken',
    };
    final client = httpClient ?? createAuthHttpClient();
    try {
      final resp = await client
          .get(Uri.parse('$base/api/generate-paper/jobs'), headers: headers)
          .timeout(const Duration(seconds: 10));
      if (resp.statusCode == 401) {
        _notifyIfUnauthorized(resp);
        return null;
      }
      if (resp.statusCode != 200) return null;
      final obj = jsonDecode(utf8.decode(resp.bodyBytes));
      if (obj is! Map) return null;
      final raw = obj['jobs'];
      if (raw is! List) return null;
      return raw
          .whereType<Map>()
          .map((m) => Map<String, dynamic>.from(m))
          .toList();
    } catch (_) {
      return null;
    } finally {
      if (httpClient == null) client.close();
    }
  }

  /// Marks a terminal job acknowledged on the server so dismissal syncs across devices.
  Future<void> ackJobById(String jobId) async {
    if (!_config.hasBackendServer || jobId.trim().isEmpty) return;
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final headers = <String, String>{
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (_activeAuthToken != null) 'Authorization': 'Bearer $_activeAuthToken',
    };
    final client = httpClient ?? createAuthHttpClient();
    try {
      await client
          .post(
            Uri.parse('$base/api/generate-paper/jobs/${Uri.encodeComponent(jobId)}/ack'),
            headers: headers,
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {
    } finally {
      if (httpClient == null) client.close();
    }
  }

  /// Appends `proxy=1` on Web for backend `/download` and `/papers/*.zip` URLs
  /// so browsers receive ZIP bytes with CORS headers instead of R2 302 redirects.
  @visibleForTesting
  Uri appendProxyQueryIfWeb(
    Uri uri, {
    String? apiBaseUrl,
    bool? forceWebProxy,
  }) {
    final useWebProxy = forceWebProxy ?? kIsWeb;
    if (!useWebProxy) return uri;
    final rawBase = (apiBaseUrl ?? _config.apiBaseUrl).trim();
    if (rawBase.isNotEmpty) {
      final baseUri = Uri.tryParse(rawBase);
      if (baseUri != null &&
          baseUri.host.isNotEmpty &&
          uri.host.isNotEmpty &&
          uri.host.toLowerCase() != baseUri.host.toLowerCase()) {
        return uri;
      }
    }
    final p = uri.path.toLowerCase();
    final needsProxy = p.contains('/download') || p.startsWith('/papers/');
    if (!needsProxy) return uri;
    if (uri.queryParameters.containsKey('proxy')) return uri;
    return uri.replace(
      queryParameters: <String, String>{
        ...uri.queryParameters,
        'proxy': '1',
      },
    );
  }

  /// Downloads a finished cloud job `.zip` and imports it into a [CelstPaper].
  /// Includes retry + Web zero-preflight `/papers/<paper_id>.zip` fallback.
  Future<CelstPaper?> downloadFinishedJobPaper(
    String jobId, {
    String? downloadUrl,
    String? paperId,
  }) async {
    if (!_config.hasBackendServer || jobId.trim().isEmpty) return null;
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final headers = <String, String>{
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (_activeAuthToken != null) 'Authorization': 'Bearer $_activeAuthToken',
    };
    final rawDownloadUri = (downloadUrl != null && downloadUrl.trim().isNotEmpty)
        ? Uri.tryParse(
            downloadUrl.startsWith('http')
                ? downloadUrl.trim()
                : (downloadUrl.startsWith('/')
                    ? '$base${downloadUrl.trim()}'
                    : '$base/${downloadUrl.trim()}'),
          )
        : null;
    final candidates = <({Uri uri, bool withAuth})>[
      (
        uri: appendProxyQueryIfWeb(
          Uri.parse('$base/api/generate-paper/jobs/${Uri.encodeComponent(jobId)}/download'),
          apiBaseUrl: base,
        ),
        withAuth: true,
      ),
      if (rawDownloadUri != null)
        (
          uri: appendProxyQueryIfWeb(rawDownloadUri, apiBaseUrl: base),
          withAuth: false,
        ),
      if (paperId != null && paperId.trim().isNotEmpty)
        (
          uri: appendProxyQueryIfWeb(
            Uri.parse('$base/papers/${Uri.encodeComponent(paperId.trim())}.zip'),
            apiBaseUrl: base,
          ),
          withAuth: false,
        ),
    ];
    final client = httpClient ?? createAuthHttpClient();
    final plainClient = httpClient ?? http.Client();
    try {
      for (final c in candidates) {
        for (var attempt = 0; attempt < 2; attempt++) {
          try {
            final resp = await (c.withAuth ? client : plainClient)
                .get(c.uri, headers: c.withAuth ? headers : null)
                .timeout(const Duration(seconds: 60));
            if (c.withAuth && resp.statusCode == 401) {
              _notifyIfUnauthorized(resp);
              return null;
            }
            if (resp.statusCode == 200 &&
                resp.bodyBytes.length > 4 &&
                resp.bodyBytes[0] == 0x50 &&
                resp.bodyBytes[1] == 0x4B) {
              final rawPaper = PaperRepository.importFromZipBytes(
                resp.bodyBytes,
                fileName: '$jobId.zip',
              );
              final resolved = _resolveRelativeVideoUrl(rawPaper, base);
              await GlyphGuard.ensurePaper(resolved);
              return resolved;
            }
            if (attempt == 0 &&
                (resp.statusCode == 429 ||
                    resp.statusCode == 503 ||
                    resp.statusCode >= 500)) {
              await Future<void>.delayed(const Duration(milliseconds: 800));
            }
          } catch (_) {
            if (attempt == 0) {
              await Future<void>.delayed(const Duration(milliseconds: 500));
            }
          }
        }
      }
      return null;
    } finally {
      if (httpClient == null) {
        client.close();
        plainClient.close();
      }
    }
  }

  /// Cancels a specific backend job explicitly requested by the user.
  Future<void> cancelJobById(String jobId) async {
    if (!_config.hasBackendServer || jobId.trim().isEmpty) return;
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final headers = <String, String>{
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (_activeAuthToken != null) 'Authorization': 'Bearer $_activeAuthToken',
    };
    await _notifyBackendCancel(
      base,
      jobId.trim(),
      headers,
      reuseClient: httpClient,
    );
    await _clearActiveJobRef(onlyJobId: jobId.trim());
  }

  AiPaperConfig get config => _config;
  bool get hasAnyEngine =>
      _config.hasBackendServer ||
      _config.hasSpark ||
      _config.hasOpenAiCompat ||
      (extraProvidersFactory?.call().any((p) =>
              p.isConfigured &&
              p.capabilities.contains(AiCapability.paperGeneration)) ??
          false);

  String get activeEngineSummary {
    final parts = <String>[];
    if (_config.hasBackendServer) parts.add('配音出卷后端');
    if (_config.hasSpark) parts.add('星火 (${_config.effectiveSparkModel})');
    if (_config.hasOpenAiCompat) {
      parts.add('通用大模型 (${_config.effectiveLlmModel})');
    }
    final extras = extraProvidersFactory?.call() ?? const [];
    for (final p in extras) {
      if (p.isConfigured &&
          p.capabilities.contains(AiCapability.paperGeneration)) {
        parts.add(p.displayName);
      }
    }
    return parts.isEmpty ? '未配置出卷引擎' : parts.join(' / ');
  }

  Future<void> loadConfig() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_prefsKey);
      if (raw == null || raw.isEmpty) return;
      final obj = jsonDecode(raw) as Map<String, dynamic>;
      String pick(String key, String fallback) =>
          obj.containsKey(key) ? ((obj[key] as String?) ?? fallback).trim() : fallback.trim();
      final rawApiBaseUrl = pick('apiBaseUrl', resolvedDefaultApiBaseUrl);
      final loadedSpark = pick('sparkApiKey', XfSparkGrader.envApiKey);
      final loadedLlmBase = pick('llmBaseUrl', OpenAiCompatClient.envBaseUrl);
      final loadedLlmKey = pick('llmApiKey', OpenAiCompatClient.envApiKey);
      final hasLocalEngine = loadedSpark.isNotEmpty ||
          (loadedLlmBase.isNotEmpty && loadedLlmKey.isNotEmpty);
      _config = AiPaperConfig(
        apiBaseUrl: (rawApiBaseUrl.isEmpty && !hasLocalEngine)
            ? resolvedDefaultApiBaseUrl
            : rawApiBaseUrl,
        apiToken: pick('apiToken', _envToken),
        llmBaseUrl: loadedLlmBase,
        llmApiKey: loadedLlmKey,
        llmModel: pick('llmModel', OpenAiCompatClient.envModel),
        sparkApiKey: loadedSpark,
        sparkBaseUrl: pick('sparkBaseUrl', XfSparkGrader.envBaseUrl),
        sparkModel: pick('sparkModel', XfSparkGrader.envModel),
        azureSpeechKey: pick('azureSpeechKey', AzureTtsClient.envKey),
        azureSpeechRegion: pick('azureSpeechRegion', AzureTtsClient.envRegion),
      );
    } catch (_) {}
  }

  Future<void> saveConfig(AiPaperConfig next) async {
    _config = AiPaperConfig(
      apiBaseUrl: next.apiBaseUrl.trim(),
      apiToken: next.apiToken.trim(),
      llmBaseUrl: next.llmBaseUrl.trim(),
      llmApiKey: next.llmApiKey.trim(),
      llmModel: next.llmModel.trim(),
      sparkApiKey: next.sparkApiKey.trim(),
      sparkBaseUrl: next.sparkBaseUrl.trim(),
      sparkModel: next.sparkModel.trim(),
      azureSpeechKey: next.azureSpeechKey.trim(),
      azureSpeechRegion: next.azureSpeechRegion.trim(),
    );
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        _prefsKey,
        jsonEncode({
          'apiBaseUrl': _config.apiBaseUrl,
          'apiToken': _config.apiToken,
          'llmBaseUrl': _config.llmBaseUrl,
          'llmApiKey': _config.llmApiKey,
          'llmModel': _config.llmModel,
          'sparkApiKey': _config.sparkApiKey,
          'sparkBaseUrl': _config.sparkBaseUrl,
          'sparkModel': _config.sparkModel,
          'azureSpeechKey': _config.azureSpeechKey,
          'azureSpeechRegion': _config.azureSpeechRegion,
        }),
      );
    } catch (_) {}
  }

  static const List<String> _randomTopics = [
    '舞狮传承',
    '维修咖啡馆',
    '古扇展览',
    '老年时装模特',
    '生态办公楼',
    '校园马拉松',
    '夜间学习夜校',
    '乡村墙画',
    '年轻人租住养老院',
    '学校图书馆改造',
    '拍摄自然摄影',
    '行走丝绸之路',
    '中国茶文化讲座',
    '乌镇戏剧节',
    '慢旅行',
    '打工度假',
    '电子作业系统',
    '植树造林',
    '野生动物保护',
    '校园园艺',
    '垃圾分类志愿活动',
    '智能机器人',
    '手工陶瓷作坊',
    '科学实验室开放日',
  ];

  static final Random _rng = Random();

  static String pickRandomTopic() {
    return _randomTopics[_rng.nextInt(_randomTopics.length)];
  }

  static const String paperSystemPrompt = '''
你是一名资深广东省高考英语听说考试（CELST）命题专家。请严格参照 2016–2025 年 40 套广东高考真题实测规律，按给定主题命制一套完整模拟卷，只输出一个合法 JSON 对象，禁止输出任何解释或 Markdown 标记。

严格遵循以下字段名：
{
  "id": "celst-ai-gen",
  "title": "AI 模拟卷 · <主题>",
  "description": "由 OpenCELST 内嵌大模型实时生成（对标 40 套广东高考真题规律）",
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "media/partA/audio.mp3",
    "text": "95-110词（中位数101词，6-8句）科普/自然/人文纪录片旁白短文，严禁出现括号或方括号",
    "highlightSentence": "从text中原样截取的一句代表性长句",
    "speakerHint": "British English",
    "prepareSec": 60,
    "recordSec": 58
  },
  "partB": {
    "title": "Part B Role Play（角色扮演）",
    "fullScore": 16,
    "scenarioZh": "角色：你是Mary。\n任务：(1) 与朋友Tom谈论<具体话题>的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
    "vocabHints": ["word（中文）", "word（中文）"],
    "dialogueAudio": "media/partB/dialogue.mp3",
    "dialoguePlayCount": 1,
    "dialogueTranscript": "双人英文对话全文（85-115词，6-8轮），每句标注 W: 或 M:",
    "threeQuestions": [
      {
        "promptZh": "10-18字直接中文问句",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["关键词"],
        "references": ["参考问句1", "参考问句2"],
        "computerReplyAudio": "media/partB/reply1.mp3",
        "computerReplyTranscript": "45-70词（4-5句）口语回答（仅单遍，严禁重复），埋设具体时间/地点/数字/原因细节",
        "replyPlayCount": 2,
        "replyGapMs": 2000
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "media/partB/question1.mp3",
        "questionEn": "具体事实细节英文提问本体（What/How/When/Why/Where/Who；仅单遍，严禁含引导语或重复）",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["答案要点"],
        "references": ["简短答", "完整句参考答案"],
        "questionPlayCount": 2,
        "questionGapMs": 2000,
        "includesLeadIn": false
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：1句精炼中文（25-45字）交代主角、核心冲突与结局。",
    "keywords": [{"en": "word", "zh": "中文"}],
    "storyAudio": "media/partC/story.mp3",
    "storyTranscript": "185-210词（中位数198词，约90-100秒）第三人称过去时记叙文独白，严禁出现括号或方括号",
    "playCount": 2,
    "prepareSec": 60,
    "recordSec": 120,
    "keyPoints": ["按时间顺序排列的9条简洁英文核心踩分点"],
    "sampleAnswer": "130-165词第三人称转述范文"
  }
}

基于 40 套真题的硬性要求：
1. Part A 严格 95-110 词、6-8 句，纪录片旁白体（引入→展开→升华），禁括号。
2. Part B 固定 Mary 与 Tom，话题具体鲜活；真实顺序为 30s 读情景→3-2-1→对话播 1 遍→三问（20s 准备→10s 提问→电脑回答播 2 遍间隔 2s）→五答（0.9s 静默缓冲→电脑提问播 2 遍间隔 2s→10s 准备→10s 作答）；对话严格 85-115 词（6-8 轮）；threeQuestions 正好 3 题（What/How/Why 约 70%，Do/Did/Is/Are 约 30%，第 2/3 问必须链式追问上一问回答的细节，电脑回答 45-70 词且仅写单遍文本、严禁重复，显式填写 replyPlayCount:2, replyGapMs:2000）；fiveAnswers 正好 5 题（第 1-2 题考对话，第 3-5 题依次考三问第 1/2/3 题回答，每题 2 条参考答案，questionEn 仅写单遍纯英文问句本体、严禁包含 Please get ready to answer 引导语，显式填写 questionPlayCount:2, questionGapMs:2000, includesLeadIn:false）。
3. Part C 主角用 Tom/Mary，第三人称过去时，严格 185-210 词（起因→转折→行动→结局），梗概 1 句中文，keywords 正好 5 个按时间序排列，keyPoints 9 条按时间序排列，禁括号；全卷人名与事实前后一致。
''';

  static const String _partASystemPrompt = '''
你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part A 模仿朗读专项题目，只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：
{"partA":{"title":"Part A Reading Aloud（模仿朗读）","fullScore":20,"modelAudio":"media/partA/audio.mp3","text":"95-110词（6-8句）科普/自然/人文纪录片旁白短文，严禁括号或方括号","highlightSentence":"从text原样截取一句代表性长句","speakerHint":"British English","prepareSec":60,"recordSec":58}}
''';

  static const String _partBSystemPrompt = '''
你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part B 角色扮演专项题目，只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：
{"partB":{"title":"Part B Role Play（角色扮演）","fullScore":16,"scenarioZh":"角色：你是Mary。\\n任务：(1) 与朋友Tom谈论<具体话题>；\\n(2) 根据谈话内容回答另一朋友的提问。","vocabHints":["word（中文）"],"dialogueAudio":"media/partB/dialogue.mp3","dialoguePlayCount":1,"dialogueTranscript":"双人对话英文全文（85-115词，6-8轮），每句以 W: 或 M: 开头","threeQuestions":[{"promptZh":"10-18字中文提问提示","prepareSec":20,"recordSec":10,"keyPoints":["关键词"],"references":["参考问句1","参考问句2"],"computerReplyAudio":"media/partB/reply1.mp3","computerReplyTranscript":"45-70词（4-5句）自然口语回答（仅单遍，严禁重复）","replyPlayCount":2,"replyGapMs":2000}],"fiveAnswers":[{"questionAudio":"media/partB/question1.mp3","questionEn":"具体事实细节英文提问本体（仅单遍，严禁含引导语或重复）","prepareSec":10,"recordSec":10,"keyPoints":["答案要点"],"references":["简短答","完整句参考答案"],"questionPlayCount":2,"questionGapMs":2000,"includesLeadIn":false}]},"dialogueLines":[{"speaker":"F","text":"..."},{"speaker":"M","text":"..."}]}
要求：严格按广东高考顺序——30s读情景→3-2-1→对话1遍→三问（20s准备→10s提问→电脑回答播2遍间隔2s）→五答（0.9s静默缓冲→电脑提问播2遍间隔2s→10s准备→10s作答）；threeQuestions 正好 3 题（computerReplyTranscript 仅写单遍），fiveAnswers 正好 5 题（第1-2题考对话，第3-5题考三问回答，questionEn 仅写纯英文问句本体，严禁包含 Please get ready to answer 引导语，includesLeadIn 固定 false）。
''';

  static const String _partCSystemPrompt = '''
你是广东省高考英语听说考试（CELST）命题专家。请仅命制 Part C 故事复述专项题目，只输出一个合法 JSON 对象，禁止解释文字或 Markdown 代码块：
{"partC":{"title":"Part C Retelling（故事复述）","fullScore":24,"storyHintZh":"梗概：1句精炼中文（25-45字）交代主角、冲突与结局。","keywords":[{"en":"word","zh":"中文"}],"storyAudio":"media/partC/story.mp3","storyTranscript":"185-210词（中位数198词）第三人称过去时记叙文独白，严禁括号或方括号","playCount":2,"prepareSec":60,"recordSec":120,"keyPoints":["按时间顺序排列的9条英文要点"],"sampleAnswer":"130-165词第三人称转述范文"}}
要求：keywords 正好 5 个按时间顺序排列，keyPoints 8-10 条。
''';

  static String _systemPromptForSection(ExamSection section) => switch (section) {
        ExamSection.partA => _partASystemPrompt,
        ExamSection.partB => _partBSystemPrompt,
        ExamSection.partC => _partCSystemPrompt,
        ExamSection.full => paperSystemPrompt,
      };

  static String _userPromptForSection(
    ExamSection section, {
    required String topic,
    required ExamDifficulty difficulty,
    required String paperId,
  }) =>
      switch (section) {
        ExamSection.partA =>
          '主题：$topic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n请仅生成 Part A 模仿朗读专项 JSON（partA.text 严格 95-110 词，6-8 句，禁括号）。',
        ExamSection.partB =>
          '主题：$topic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n请仅生成 Part B 角色扮演专项 JSON（dialogueTranscript 85-115 词，threeQuestions 正好 3 题且电脑回答 45-70 词、单遍、replyPlayCount:2/replyGapMs:2000，fiveAnswers 正好 5 题、questionEn 仅纯英文问句本体不含引导语、questionPlayCount:2/questionGapMs:2000/includesLeadIn:false）。',
        ExamSection.partC =>
          '主题：$topic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n请仅生成 Part C 故事复述专项 JSON（storyTranscript 严格 185-210 词，keywords 正好 5 个，keyPoints 8-10 条，禁括号）。',
        ExamSection.full =>
          '主题：$topic\n难度档位：${difficulty.label}\n${difficulty.promptInstruction}\n试卷ID：$paperId\n请生成完整模拟卷 JSON。严格遵循 40 套真题实测词数：partA.text 95-110 词（6-8句），partB.dialogueTranscript 85-115 词（6-8轮），每题电脑回答 45-70 词，partC.storyTranscript 185-210 词（约90-100秒），五答按信息出现顺序（第1-2题考对话，第3-5题考三问回答）。',
      };

  /// One-click generation with random topic & automatic fallback:
  /// Backend (random video-first Part A + real MP3s) -> Spark-X2.6-4B single pipeline -> optional extensible OpenAI-compatible provider.
  Future<CelstPaper> generatePaper({
    String topic = '',
    ExamDifficulty difficulty = ExamDifficulty.standard,
    ExamSection section = ExamSection.full,
    void Function(String status)? onStatus,
    void Function(AiGenerationProgress progress)? onProgress,
    AiGenerationCancelToken? cancelToken,
  }) async {
    cancelToken?.throwIfCancelled();
    final trimmed = topic.trim();
    final effectiveTopic = (trimmed.isEmpty || trimmed == '随机')
        ? pickRandomTopic()
        : trimmed;
    final suffix = _rng.nextInt(0x10000).toRadixString(16).padLeft(4, '0');
    final paperId = 'celst-ai-${DateTime.now().millisecondsSinceEpoch}-$suffix';
    final errors = <String>[];
    final systemPrompt = _systemPromptForSection(section);
    final promptText = _userPromptForSection(
      section,
      topic: effectiveTopic,
      difficulty: difficulty,
      paperId: paperId,
    );
    final targetLabel = section.isSectionTraining
        ? '${section.shortLabel} 专项'
        : '模拟卷';
    final scriptStepLabel = section.isSectionTraining
        ? 'AI 命制 ${section.shortLabel} 专项'
        : '全卷剧本';
    final readyStageLabel = section.isSectionTraining
        ? '${section.shortLabel} 专项已就绪'
        : '模拟卷已就绪';

    AiGenerationProgress? lastEmittedProgress;
    void reportProgress(AiGenerationProgress progress) {
      lastEmittedProgress = progress;
      onProgress?.call(progress);
    }

    void emitDirectProgress({
      required String engine,
      required double value,
      required String stage,
      required int activeIdx,
      String detail = '',
      bool allDone = false,
      String? failedDetail,
    }) {
      if (cancelToken?.isCancelled == true) return;
      onStatus?.call(detail.isNotEmpty ? detail : stage);
      final steps = [
        AiGenerationStep(
          key: 'llm_script',
          label: section.isSectionTraining
              ? '调用 $engine 命制 ${section.shortLabel} 专项'
              : '调用 $engine 命制全卷剧本',
          status: allDone || activeIdx > 0
              ? AiStepStatus.done
              : (failedDetail != null ? AiStepStatus.failed : AiStepStatus.running),
          detail: activeIdx == 0 ? (failedDetail ?? detail) : '',
        ),
        AiGenerationStep(
          key: 'contract_check',
          label: section.isSectionTraining ? '校验专项结构与词数' : '校验真题结构与词数',
          status: allDone || activeIdx > 1
              ? AiStepStatus.done
              : (activeIdx == 1
                  ? (failedDetail != null ? AiStepStatus.failed : AiStepStatus.running)
                  : AiStepStatus.pending),
          detail: activeIdx == 1 ? (failedDetail ?? detail) : '',
        ),
        AiGenerationStep(
          key: 'tts_packaging',
          label: _config.hasAzureTts
              ? (section.isSectionTraining
                  ? '合成 ${section.shortLabel} 专项配音'
                  : '合成试卷配音')
              : '跳过独立配音（使用纯文本模式）',
          status: allDone
              ? AiStepStatus.done
              : (activeIdx == 2
                  ? (failedDetail != null ? AiStepStatus.failed : AiStepStatus.running)
                  : AiStepStatus.pending),
          detail: activeIdx == 2 ? (failedDetail ?? detail) : '',
        ),
      ];
      reportProgress(
        AiGenerationProgress(
          progress: value,
          stageLabel: stage,
          detail: detail,
          engineLabel: engine,
          isEstimated: true,
          steps: steps,
          failed: failedDetail != null,
          errorMessage: failedDetail,
        ),
      );
    }

    // 1. Prefer backend VPS returning full .zip (or lightweight script-only + local Edge TTS on native)
    if (_config.hasBackendServer) {
      cancelToken?.throwIfCancelled();
      if (preferClientSidePackaging) {
        try {
          final generatedLocal = await _generateViaClientSidePackaging(
            paperId: paperId,
            topic: effectiveTopic,
            difficulty: difficulty,
            section: section,
            onStatus: onStatus,
            onProgress: reportProgress,
            cancelToken: cancelToken,
          );
          if (generatedLocal != null) {
            await GlyphGuard.ensurePaper(generatedLocal);
            unawaited(
              _contributeClientPaperToR2(
                generatedLocal,
                topic: effectiveTopic,
              ),
            );
            return generatedLocal;
          }
        } on AiGenerationCancelledException {
          rethrow;
        } on AiProRequiredException {
          rethrow;
        } catch (_) {
          if (cancelToken?.isCancelled == true) {
            throw const AiGenerationCancelledException();
          }
          // Fall back cleanly to lightweight VPS packaging below.
        }
      }
      try {
        if (cancelToken?.isCancelled != true) {
          onStatus?.call(
            section == ExamSection.partA
                ? '正在抓取视频并生成「${difficulty.label}」Part A 专项（约 15~30 秒）...'
                : (section.isSectionTraining
                    ? '正在生成「${difficulty.label}」$targetLabel（约 15~30 秒）...'
                    : '正在随机抓取视频并生成「${difficulty.label}」模拟卷（约 20~40 秒）...'),
          );
        }
        final generated = await _generateViaBackend(
          paperId,
          difficulty,
          section: section,
          onStatus: onStatus,
          onProgress: reportProgress,
          cancelToken: cancelToken,
        );
        await GlyphGuard.ensurePaper(generated);
        return generated;
      } on AiGenerationCancelledException {
        rethrow;
      } on AiProRequiredException {
        rethrow;
      } catch (e) {
        if (cancelToken?.isCancelled == true) {
          throw const AiGenerationCancelledException();
        }
        errors.add('出卷后端: ${_sanitizeError(e, _config.apiToken)}');
      }
    }

    // 2. Embedded Spark-X2.6-4B HTTP single pipeline (default local fallback)
    if (_config.hasSpark) {
      cancelToken?.throwIfCancelled();
      final sparkName = '星火 ${_config.effectiveSparkModel}';
      try {
        emitDirectProgress(
          engine: sparkName,
          value: 0.22,
          stage: '正在调用讯飞星火 ${_config.effectiveSparkModel} 实时命制「${difficulty.label}」$targetLabel...',
          activeIdx: 0,
        );
        final spark = sparkGraderFactory?.call(_config) ??
            XfSparkGrader(
              apiKey: _config.sparkApiKey,
              baseUrl: _config.effectiveSparkBaseUrl,
              model: _config.effectiveSparkModel,
            );
        final raw = await spark.generateJsonText(
          systemInstruction: systemPrompt,
          prompt: promptText,
          temperature: 0.6,
          maxTokens: 8192,
          timeout: const Duration(seconds: 95),
        );
        cancelToken?.throwIfCancelled();
        emitDirectProgress(
          engine: sparkName,
          value: 0.68,
          stage: '正在校验$scriptStepLabel结构与词数...',
          activeIdx: 1,
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
          section: section,
        );
        cancelToken?.throwIfCancelled();
        final finalized = await _attachAzureAudioIfConfigured(
          paper,
          raw,
          (msg) => emitDirectProgress(
            engine: sparkName,
            value: 0.85,
            stage: msg,
            activeIdx: 2,
            detail: msg,
          ),
        );
        cancelToken?.throwIfCancelled();
        await GlyphGuard.ensurePaper(finalized);
        unawaited(
          _contributeClientPaperToR2(
            finalized,
            topic: effectiveTopic,
          ),
        );
        emitDirectProgress(
          engine: sparkName,
          value: 1.0,
          stage: readyStageLabel,
          activeIdx: 3,
          allDone: true,
        );
        return finalized;
      } on AiGenerationCancelledException {
        rethrow;
      } on AiProRequiredException {
        rethrow;
      } catch (e) {
        if (cancelToken?.isCancelled == true) {
          throw const AiGenerationCancelledException();
        }
        errors.add(
          '$sparkName: ${_sanitizeError(e, _config.sparkApiKey)}',
        );
      }
    }

    // 3. Optional embedded OpenAI-compatible LLM / extensible provider channel (single-AI execution)
    if (_config.hasOpenAiCompat) {
      cancelToken?.throwIfCancelled();
      final llmName = _config.effectiveLlmModel;
      try {
        emitDirectProgress(
          engine: llmName,
          value: 0.22,
          stage: '正在调用 $llmName 实时命制「${difficulty.label}」$targetLabel...',
          activeIdx: 0,
        );
        final client = OpenAiCompatClient(
          baseUrl: _config.llmBaseUrl,
          apiKey: _config.llmApiKey,
          model: _config.effectiveLlmModel,
        );
        final raw = await client.generateJsonText(
          systemInstruction: systemPrompt,
          prompt: promptText,
          temperature: 0.7,
        );
        cancelToken?.throwIfCancelled();
        emitDirectProgress(
          engine: llmName,
          value: 0.68,
          stage: '正在校验$scriptStepLabel结构与词数...',
          activeIdx: 1,
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
          section: section,
        );
        cancelToken?.throwIfCancelled();
        final finalized = await _attachAzureAudioIfConfigured(
          paper,
          raw,
          (msg) => emitDirectProgress(
            engine: llmName,
            value: 0.85,
            stage: msg,
            activeIdx: 2,
            detail: msg,
          ),
        );
        cancelToken?.throwIfCancelled();
        await GlyphGuard.ensurePaper(finalized);
        unawaited(
          _contributeClientPaperToR2(
            finalized,
            topic: effectiveTopic,
          ),
        );
        emitDirectProgress(
          engine: llmName,
          value: 1.0,
          stage: readyStageLabel,
          activeIdx: 3,
          allDone: true,
        );
        return finalized;
      } on AiGenerationCancelledException {
        rethrow;
      } on AiProRequiredException {
        rethrow;
      } catch (e) {
        if (cancelToken?.isCancelled == true) {
          throw const AiGenerationCancelledException();
        }
        errors.add(
          '$llmName: ${_sanitizeError(e, _config.llmApiKey)}',
        );
      }
    }

    // 4. Future extensible AiLlmProvider channel (paperGeneration capability)
    final extraRegistry = AiProviderRegistry(
      extraProvidersFactory?.call() ?? const [],
    );
    final extraProvider = extraRegistry.primaryFor(AiCapability.paperGeneration);
    if (extraProvider != null) {
      cancelToken?.throwIfCancelled();
      final pName = extraProvider.displayName;
      try {
        emitDirectProgress(
          engine: pName,
          value: 0.22,
          stage: '正在调用 $pName 实时命制「${difficulty.label}」$targetLabel...',
          activeIdx: 0,
        );
        final raw = await extraProvider.generateJsonText(
          systemInstruction: systemPrompt,
          prompt: promptText,
          temperature: 0.7,
        );
        cancelToken?.throwIfCancelled();
        emitDirectProgress(
          engine: pName,
          value: 0.68,
          stage: '正在校验$scriptStepLabel结构与词数...',
          activeIdx: 1,
        );
        final paper = parseAndValidateAiPaperJson(
          raw,
          fallbackId: paperId,
          topic: effectiveTopic,
          difficulty: difficulty,
          section: section,
        );
        cancelToken?.throwIfCancelled();
        final finalized = await _attachAzureAudioIfConfigured(
          paper,
          raw,
          (msg) => emitDirectProgress(
            engine: pName,
            value: 0.85,
            stage: msg,
            activeIdx: 2,
            detail: msg,
          ),
        );
        cancelToken?.throwIfCancelled();
        await GlyphGuard.ensurePaper(finalized);
        unawaited(
          _contributeClientPaperToR2(
            finalized,
            topic: effectiveTopic,
          ),
        );
        emitDirectProgress(
          engine: pName,
          value: 1.0,
          stage: readyStageLabel,
          activeIdx: 3,
          allDone: true,
        );
        return finalized;
      } on AiGenerationCancelledException {
        rethrow;
      } on AiProRequiredException {
        rethrow;
      } catch (e) {
        if (cancelToken?.isCancelled == true) {
          throw const AiGenerationCancelledException();
        }
        errors.add('$pName: ${_sanitizeError(e, '')}');
      }
    }

    cancelToken?.throwIfCancelled();
    if (errors.isEmpty) {
      const msg = '未配置出卷后端地址（AI_API_BASE_URL）及任何本地 AI 模型，无法发起出卷请求';
      onProgress?.call(
        AiGenerationProgress(
          progress: 0.05,
          stageLabel: '生成失败',
          engineLabel: '未配置引擎',
          steps: AiGenerationProgress.buildBackendSteps(
            activeIndex: 0,
            failedDetail: msg,
            section: section,
          ),
          failed: true,
          errorMessage: msg,
        ),
      );
      throw StateError(msg);
    }
    final summary = errors.length == 1
        ? errors.first
        : '所有出卷引擎均失败：${errors.join("；")}';
    onProgress?.call(
      _buildFailureProgress(lastEmittedProgress, summary, section: section),
    );
    throw StateError(summary);
  }

  static AiGenerationProgress _buildFailureProgress(
    AiGenerationProgress? last,
    String summary, {
    ExamSection section = ExamSection.full,
  }) {
    if (last == null) {
      return AiGenerationProgress(
        progress: 0.25,
        stageLabel: '生成失败',
        engineLabel: '出卷异常',
        steps: AiGenerationProgress.buildBackendSteps(
          activeIndex: section == ExamSection.partA || section == ExamSection.full
              ? 1
              : 0,
          failedDetail: summary,
          section: section,
        ),
        failed: true,
        errorMessage: summary,
      );
    }
    List<AiGenerationStep> updatedSteps;
    if (last.steps.isEmpty) {
      updatedSteps = AiGenerationProgress.buildBackendSteps(
        activeIndex: section == ExamSection.partA || section == ExamSection.full
            ? 1
            : 0,
        failedDetail: summary,
        section: section,
      );
    } else if (last.steps.any((s) => s.status == AiStepStatus.failed)) {
      updatedSteps = last.steps
          .map(
            (s) => s.status == AiStepStatus.failed && s.detail.trim().isEmpty
                ? s.copyWith(detail: summary)
                : s,
          )
          .toList();
    } else if (last.steps.any((s) => s.status == AiStepStatus.running)) {
      var marked = false;
      updatedSteps = last.steps.map((s) {
        if (!marked && s.status == AiStepStatus.running) {
          marked = true;
          return s.copyWith(status: AiStepStatus.failed, detail: summary);
        }
        return s;
      }).toList();
    } else {
      updatedSteps = List<AiGenerationStep>.from(last.steps);
      final idx = updatedSteps.length - 1;
      updatedSteps[idx] = updatedSteps[idx].copyWith(
        status: AiStepStatus.failed,
        detail: summary,
      );
    }
    return last.copyWith(
      progress: last.progress.clamp(0.05, 0.99),
      stageLabel: '生成失败',
      engineLabel:
          last.engineLabel.trim().isNotEmpty ? last.engineLabel : '出卷异常',
      steps: updatedSteps,
      failed: true,
      errorMessage: summary,
    );
  }

  static String _extractBackendErrorMessage(
    int statusCode,
    Uint8List bodyBytes,
  ) {
    final raw = utf8.decode(bodyBytes, allowMalformed: true).trim();
    if (raw.isEmpty) {
      return 'HTTP $statusCode（服务端未返回错误详情）';
    }
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map) {
        for (final key in const ['error', 'detail', 'message']) {
          final val = decoded[key]?.toString().trim() ?? '';
          if (val.isNotEmpty) {
            return 'HTTP $statusCode: $val';
          }
        }
      }
    } catch (_) {}
    final lower = raw.toLowerCase();
    if (lower.contains('<!doctype') ||
        lower.contains('<html') ||
        lower.contains('<title>')) {
      final titleMatch = RegExp(
        r'<title[^>]*>([\s\S]*?)</title>',
        caseSensitive: false,
      ).firstMatch(raw);
      final title = titleMatch?.group(1)?.replaceAll(RegExp(r'\s+'), ' ').trim() ?? '';
      if (title.isNotEmpty) {
        return 'HTTP $statusCode（上游网关错误：$title）';
      }
      return 'HTTP $statusCode（上游网关返回非 JSON 错误页）';
    }
    final collapsed = raw.replaceAll(RegExp(r'\s+'), ' ').trim();
    final clipped = collapsed.length > 240
        ? '${collapsed.substring(0, 237)}...'
        : collapsed;
    return 'HTTP $statusCode: $clipped';
  }

  String _sanitizeError(Object error, String secret) {
    var msg = error
        .toString()
        .replaceFirst(RegExp(r'^Bad state:\s*'), '')
        .replaceFirst(RegExp(r'^Exception:\s*'), '');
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

  Never _throwProOrAuthException(http.Response resp) {
    if (resp.statusCode == 401) {
      _notifyIfUnauthorized(resp);
    }
    final raw = utf8.decode(resp.bodyBytes, allowMalformed: true);
    String message = resp.statusCode == 401
        ? '请先登录后再使用 AI 生成模拟卷'
        : '当前账号无权继续 AI 生成模拟卷，请升级 Premium';
    String? code = resp.statusCode == 401 ? 'unauthorized' : 'pro_required_ai_gen';
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map) {
        final err = (decoded['error'] ?? decoded['detail'] ?? '').toString().trim();
        if (err.isNotEmpty) message = err;
        final c = decoded['code']?.toString().trim();
        if (c != null && c.isNotEmpty) code = c;
      }
    } catch (_) {}
    throw AiProRequiredException(message, code: code);
  }

  CelstPaper resolveRelativeVideoUrl(CelstPaper paper, String base) =>
      _resolveRelativeVideoUrl(paper, base);

  CelstPaper _resolveRelativeVideoUrl(CelstPaper paper, String base) {
    final rawVideoUrl = paper.partA.videoUrl;
    if (rawVideoUrl != null &&
        rawVideoUrl.startsWith('/') &&
        !rawVideoUrl.startsWith('//')) {
      final resolved = '$base$rawVideoUrl';
      return CelstPaper(
        section: paper.section,
        id: paper.id,
        title: paper.title,
        description: paper.description,
        sourceType: paper.sourceType,
        sourceLabel: paper.sourceLabel,
        flow: paper.flow,
        prompts: paper.prompts,
        partA: PartAData(
          title: paper.partA.title,
          fullScore: paper.partA.fullScore,
          modelAudio: paper.partA.modelAudio,
          videoAsset: paper.partA.videoAsset,
          videoUrl: resolved,
          sourceBvid: paper.partA.sourceBvid,
          sourceCid: paper.partA.sourceCid,
          sourcePage: paper.partA.sourcePage,
          sourceUrl: paper.partA.sourceUrl,
          videoTimeline: paper.partA.videoTimeline,
          videoSource: paper.partA.videoSource,
          burnedInSubtitles: paper.partA.burnedInSubtitles,
          subtitles: paper.partA.subtitles,
          text: paper.partA.text,
          highlightSentence: paper.partA.highlightSentence,
          speakerHint: paper.partA.speakerHint,
          prepareSec: paper.partA.prepareSec,
          recordSec: paper.partA.recordSec,
          durationSec: paper.partA.durationSec,
        ),
        partB: paper.partB,
        partC: paper.partC,
        audioAssets: paper.audioAssets,
      );
    }
    return paper;
  }

  Future<void> _waitOrCancel(
    Duration delay,
    AiGenerationCancelToken? cancelToken,
  ) async {
    cancelToken?.throwIfCancelled();
    if (delay <= Duration.zero) return;
    if (cancelToken == null) {
      await Future.delayed(delay);
      return;
    }
    final completer = Completer<void>();
    Timer? timer;
    void onCancel() {
      timer?.cancel();
      if (!completer.isCompleted) {
        completer.completeError(const AiGenerationCancelledException());
      }
    }

    cancelToken.addListener(onCancel);
    if (cancelToken.isCancelled) {
      cancelToken.removeListener(onCancel);
      throw const AiGenerationCancelledException();
    }
    timer = Timer(delay, () {
      if (!completer.isCompleted) {
        completer.complete();
      }
    });
    try {
      await completer.future;
    } finally {
      timer.cancel();
      cancelToken.removeListener(onCancel);
    }
  }

  Future<void> _postCancelWithRetry(
    Uri uri,
    Map<String, String> headers, {
    String? body,
    http.Client? reuseClient,
  }) async {
    bool isTransientStatus(int code) =>
        code == 429 || code == 502 || code == 503 || code == 504;

    final client = reuseClient ?? createAuthHttpClient();
    final ownsClient = reuseClient == null;
    try {
      for (var attempt = 1; attempt <= 3; attempt++) {
        try {
          final resp = await client
              .post(uri, headers: headers, body: body)
              .timeout(const Duration(seconds: 8));
          if (resp.statusCode >= 200 && resp.statusCode < 300) {
            return;
          }
          if (resp.statusCode == 400 ||
              resp.statusCode == 404 ||
              resp.statusCode == 405) {
            return;
          }
          if (!isTransientStatus(resp.statusCode) || attempt == 3) {
            return;
          }
        } on http.ClientException {
          if (attempt == 3) return;
        } on TimeoutException {
          if (attempt == 3) return;
        } catch (_) {
          return;
        }
        final delay = pollInterval == Duration.zero
            ? Duration.zero
            : Duration(milliseconds: 400 * attempt);
        if (delay > Duration.zero) {
          await Future<void>.delayed(delay);
        }
      }
    } finally {
      if (ownsClient) {
        client.close();
      }
    }
  }

  Future<void> _notifyBackendCancel(
    String base,
    String jobId,
    Map<String, String> headers, {
    http.Client? reuseClient,
  }) async {
    final uri = Uri.parse('$base/api/generate-paper/jobs/$jobId/cancel');
    await _postCancelWithRetry(uri, headers, reuseClient: reuseClient);
  }

  Future<void> _notifyBackendCancelByPaperId(
    String base,
    String paperId,
    Map<String, String> headers, {
    http.Client? reuseClient,
  }) async {
    final uri = Uri.parse('$base/api/generate-paper/jobs/cancel');
    final jsonHeaders = <String, String>{
      'Content-Type': 'application/json',
      ...headers,
    };
    await _postCancelWithRetry(
      uri,
      jsonHeaders,
      body: jsonEncode({'paper_id': paperId}),
      reuseClient: reuseClient,
    );
  }

  Future<CelstPaper> _generateViaBackend(
    String paperId,
    ExamDifficulty difficulty, {
    ExamSection section = ExamSection.full,
    void Function(String status)? onStatus,
    void Function(AiGenerationProgress progress)? onProgress,
    AiGenerationCancelToken? cancelToken,
  }) async {
    final base = _config.apiBaseUrl.endsWith('/')
        ? _config.apiBaseUrl.substring(0, _config.apiBaseUrl.length - 1)
        : _config.apiBaseUrl;
    final authTok = _activeAuthToken;
    final postHeaders = <String, String>{
      'Content-Type': 'application/json',
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (authTok != null) 'Authorization': 'Bearer $authTok',
    };
    final getHeaders = <String, String>{
      'Accept': 'application/json',
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (authTok != null) 'Authorization': 'Bearer $authTok',
    };
    final downloadHeaders = <String, String>{
      if (_config.apiToken.isNotEmpty) 'X-Access-Token': _config.apiToken,
      if (authTok != null) 'Authorization': 'Bearer $authTok',
    };
    final clientId = await _getOrCreateClientId();
    final modelSettings = await BaseModelSettings.load();
    final customCfg = await AssistantCustomLlm.load();
    final useCustomPaper =
        BaseModelCatalog.isCustomModelId(modelSettings.paperModelId) &&
            customCfg.isActive &&
            customCfg.apiKey.trim().isNotEmpty;
    final body = jsonEncode({
      'paper_id': paperId,
      'difficulty': difficulty.code,
      'section': section.code,
      'client_id': clientId,
      'model': modelSettings.paperModelId,
      if (useCustomPaper)
        'custom_llm': {
          'protocol': customCfg.protocol,
          'base_url': customCfg.baseUrl.trim(),
          'api_key': customCfg.apiKey.trim(),
          'model':
              BaseModelCatalog.extractCustomModelName(modelSettings.paperModelId),
        },
    });
    final exitGuard = installWebJobExitGuard(
      cancelUrl: '$base/api/generate-paper/jobs/cancel',
      paperId: paperId,
      accessToken: _config.apiToken,
    );
    final ownsClient = httpClient == null;
    final client = httpClient ?? createAuthHttpClient();
    var clientClosed = false;
    String? activeJobId;
    var createRequestStarted = false;
    var cancelNotifiedForJob = false;
    var cancelNotifiedForPaper = false;
    Timer? estTimer;

    void emitProgress(AiGenerationProgress p) {
      if (cancelToken?.isCancelled == true) return;
      onProgress?.call(p);
    }

    void emitStatus(String s) {
      if (cancelToken?.isCancelled == true) return;
      onStatus?.call(s);
    }

    void notifyCancelJob(String jid) {
      if (jid.isEmpty || cancelNotifiedForJob) return;
      cancelNotifiedForJob = true;
      unawaited(
        _notifyBackendCancel(
          base,
          jid,
          downloadHeaders,
          reuseClient: ownsClient ? null : client,
        ),
      );
    }

    void notifyCancelPaper() {
      if (paperId.isEmpty || cancelNotifiedForPaper) return;
      cancelNotifiedForPaper = true;
      unawaited(
        _notifyBackendCancelByPaperId(
          base,
          paperId,
          downloadHeaders,
          reuseClient: ownsClient ? null : client,
        ),
      );
    }

    void onCancel() {
      estTimer?.cancel();
      if (cancelToken?.isDetached != true) {
        final jid = activeJobId;
        if (jid != null && jid.isNotEmpty) {
          notifyCancelJob(jid);
        } else if (createRequestStarted) {
          notifyCancelPaper();
        }
      }
      if (ownsClient && !clientClosed) {
        clientClosed = true;
        client.close();
      }
    }

    cancelToken?.addListener(onCancel);

    bool isTransientStatus(int code) =>
        code == 429 || code == 502 || code == 503 || code == 504;

    Duration retryDelay(int attempt) {
      if (pollInterval == Duration.zero) return Duration.zero;
      return Duration(
        milliseconds: min(3000, pollInterval.inMilliseconds * attempt),
      );
    }

    try {
      cancelToken?.throwIfCancelled();
      // Try async progress-job endpoint first (retry once on transient fetch errors).
      emitProgress(
        AiGenerationProgress.initial(
          engineLabel: '云端实时进度',
          section: section,
        ),
      );
      http.Response createResp;
      createRequestStarted = true;
      try {
        createResp = await client
            .post(
              Uri.parse('$base/api/generate-paper/jobs'),
              headers: postHeaders,
              body: body,
            )
            .timeout(const Duration(seconds: 30));
      } on http.ClientException {
        if (cancelToken?.isCancelled == true) {
          throw const AiGenerationCancelledException();
        }
        await _waitOrCancel(retryDelay(1), cancelToken);
        createResp = await client
            .post(
              Uri.parse('$base/api/generate-paper/jobs'),
              headers: postHeaders,
              body: body,
            )
            .timeout(const Duration(seconds: 30));
      }
      if (cancelToken?.isCancelled == true && cancelToken?.isDetached != true) {
        if (createResp.statusCode == 200 ||
            createResp.statusCode == 201 ||
            createResp.statusCode == 202) {
          try {
            final lateCreated = jsonDecode(
              utf8.decode(createResp.bodyBytes, allowMalformed: true),
            );
            if (lateCreated is Map<String, dynamic>) {
              final lateJobId = (lateCreated['job_id'] ?? '').toString().trim();
              if (lateJobId.isNotEmpty) {
                activeJobId = lateJobId;
                notifyCancelJob(lateJobId);
              }
            }
          } catch (_) {}
        }
        throw const AiGenerationCancelledException();
      }
      if (cancelToken?.isDetached == true) {
        throw const AiGenerationCancelledException();
      }

      if (createResp.statusCode == 200 ||
          createResp.statusCode == 201 ||
          createResp.statusCode == 202) {
        final createdJson = jsonDecode(
          utf8.decode(createResp.bodyBytes, allowMalformed: true),
        ) as Map<String, dynamic>;
        final jobId = (createdJson['job_id'] ?? '').toString().trim();
        if (jobId.isEmpty) {
          throw StateError('出卷任务缺少 job_id');
        }
        activeJobId = jobId;
        cancelToken?.setBackendJobId(jobId);
        exitGuard.updateJobId(jobId);
        await _saveActiveJobRef(jobId);
        if (cancelToken?.isCancelled == true && cancelToken?.isDetached != true) {
          notifyCancelJob(jobId);
          throw const AiGenerationCancelledException();
        }
        if (cancelToken?.isDetached == true) {
          throw const AiGenerationCancelledException();
        }
        if ((createdJson['status'] ?? '').toString().toLowerCase() ==
            'cancelled') {
          throw const AiGenerationCancelledException();
        }
        var maxProgress = 0.05;
        final initial = AiGenerationProgress.fromJobJson(
          createdJson,
          minProgress: maxProgress,
          section: section,
        );
        maxProgress = max(maxProgress, initial.progress);
        var lastSnap = initial;
        var consecutiveTransientErrors = 0;
        const maxTransientPollErrors = 6;
        emitProgress(initial);
        emitStatus(initial.stageLabel);

        final deadline = DateTime.now().add(backendJobTimeout);
        while (DateTime.now().isBefore(deadline)) {
          cancelToken?.throwIfCancelled();
          http.Response statusResp;
          try {
            statusResp = await client
                .get(
                  Uri.parse('$base/api/generate-paper/jobs/$jobId'),
                  headers: getHeaders,
                )
                .timeout(const Duration(seconds: 30));
          } on http.ClientException {
            if (cancelToken?.isCancelled == true) {
              throw const AiGenerationCancelledException();
            }
            consecutiveTransientErrors += 1;
            if (consecutiveTransientErrors > maxTransientPollErrors) rethrow;
            emitProgress(
              lastSnap.copyWith(
                detail:
                    '网络波动，正在自动重试（$consecutiveTransientErrors/$maxTransientPollErrors）...',
              ),
            );
            await _waitOrCancel(retryDelay(consecutiveTransientErrors), cancelToken);
            continue;
          } on TimeoutException {
            if (cancelToken?.isCancelled == true) {
              throw const AiGenerationCancelledException();
            }
            consecutiveTransientErrors += 1;
            if (consecutiveTransientErrors > maxTransientPollErrors) rethrow;
            emitProgress(
              lastSnap.copyWith(
                detail:
                    '网络波动，正在自动重试（$consecutiveTransientErrors/$maxTransientPollErrors）...',
              ),
            );
            await _waitOrCancel(retryDelay(consecutiveTransientErrors), cancelToken);
            continue;
          }
          cancelToken?.throwIfCancelled();
          if (statusResp.statusCode != 200) {
            if (isTransientStatus(statusResp.statusCode)) {
              consecutiveTransientErrors += 1;
              if (consecutiveTransientErrors <= maxTransientPollErrors) {
                emitProgress(
                  lastSnap.copyWith(
                    detail:
                        '网络波动，正在自动重试（$consecutiveTransientErrors/$maxTransientPollErrors）...',
                  ),
                );
                await _waitOrCancel(
                  retryDelay(consecutiveTransientErrors),
                  cancelToken,
                );
                continue;
              }
            }
            final msg = _extractBackendErrorMessage(
              statusResp.statusCode,
              statusResp.bodyBytes,
            );
            throw StateError(msg);
          }
          consecutiveTransientErrors = 0;
          final statusJson = jsonDecode(
            utf8.decode(statusResp.bodyBytes, allowMalformed: true),
          ) as Map<String, dynamic>;
          final jobStatus = (statusJson['status'] ?? '').toString().toLowerCase();
          final snap = AiGenerationProgress.fromJobJson(
            statusJson,
            minProgress: maxProgress,
            section: section,
          );
          if (jobStatus != 'succeeded') {
            maxProgress = max(maxProgress, snap.progress);
            lastSnap = snap;
          }

          if (jobStatus == 'cancelled') {
            throw const AiGenerationCancelledException();
          }
          if (jobStatus == 'failed') {
            emitProgress(snap);
            throw StateError(snap.errorMessage ?? '云端出卷任务失败');
          }
          if (jobStatus == 'succeeded') {
            cancelToken?.throwIfCancelled();
            final downloadProgress = min(0.98, max(maxProgress, 0.96));
            final downloadSnap = snap.copyWith(
              progress: downloadProgress,
              stageLabel: '正在下载并解析题包...',
              detail: '题包已生成，正在下载...',
            );
            maxProgress = downloadProgress;
            lastSnap = downloadSnap;
            emitProgress(downloadSnap);
            emitStatus('正在下载并解析题包...');

            bool isValidZipResponse(http.Response r) =>
                r.statusCode == 200 &&
                r.bodyBytes.length >= 4 &&
                r.bodyBytes[0] == 0x50 &&
                r.bodyBytes[1] == 0x4B;

            Future<http.Response> getWithOptionalFreshClient(
              Uri uri,
              Map<String, String> headers, {
              required bool useFreshClient,
              bool withCredentials = true,
            }) async {
              if (!useFreshClient) {
                return client
                    .get(uri, headers: headers)
                    .timeout(const Duration(seconds: 60));
              }
              final fresh =
                  withCredentials ? createAuthHttpClient() : http.Client();
              void abortFresh() => fresh.close();
              cancelToken?.addListener(abortFresh);
              try {
                cancelToken?.throwIfCancelled();
                return await fresh
                    .get(uri, headers: headers)
                    .timeout(const Duration(seconds: 60));
              } finally {
                cancelToken?.removeListener(abortFresh);
                fresh.close();
              }
            }

            final resolvedPaperId =
                (statusJson['paper_id'] ?? paperId).toString().trim();
            final rawDownloadUrl =
                (statusJson['download_url'] ?? '').toString().trim();
            Uri? fallbackUri;
            if (rawDownloadUrl.isNotEmpty) {
              if (rawDownloadUrl.startsWith('http://') ||
                  rawDownloadUrl.startsWith('https://')) {
                fallbackUri = Uri.tryParse(rawDownloadUrl);
              } else {
                final normalizedPath = rawDownloadUrl.startsWith('/')
                    ? rawDownloadUrl
                    : '/$rawDownloadUrl';
                fallbackUri = Uri.tryParse('$base$normalizedPath');
              }
            } else if (resolvedPaperId.isNotEmpty) {
              fallbackUri = Uri.tryParse('$base/papers/$resolvedPaperId.zip');
            }
            if (fallbackUri != null) {
              fallbackUri = appendProxyQueryIfWeb(
                fallbackUri,
                apiBaseUrl: base,
              );
            }

            http.Response? dlResp;
            Object? lastDownloadError;
            StackTrace? lastDownloadStack;
            http.Response? lastBadResp;

            // Phase 1: primary job download endpoint (2 attempts).
            final primaryUri = Uri.parse(
              kIsWeb
                  ? '$base/api/generate-paper/jobs/$jobId/download?proxy=1'
                  : '$base/api/generate-paper/jobs/$jobId/download',
            );
            for (var attempt = 1; attempt <= 2; attempt++) {
              cancelToken?.throwIfCancelled();
              try {
                final candidate = await getWithOptionalFreshClient(
                  primaryUri,
                  downloadHeaders,
                  useFreshClient: ownsClient && attempt > 1,
                );
                if (isValidZipResponse(candidate)) {
                  dlResp = candidate;
                  break;
                }
                lastBadResp = candidate;
                lastDownloadError = null;
                lastDownloadStack = null;
                if (!isTransientStatus(candidate.statusCode) &&
                    candidate.statusCode != 200) {
                  // Break to fallback channel if available (e.g. 404/409/410/500).
                  break;
                }
              } on http.ClientException catch (err, st) {
                if (cancelToken?.isCancelled == true) {
                  throw const AiGenerationCancelledException();
                }
                lastDownloadError = err;
                lastDownloadStack = st;
              } on TimeoutException catch (err, st) {
                if (cancelToken?.isCancelled == true) {
                  throw const AiGenerationCancelledException();
                }
                lastDownloadError = err;
                lastDownloadStack = st;
              }
              if (attempt < 2) {
                await _waitOrCancel(
                  pollInterval == Duration.zero
                      ? Duration.zero
                      : Duration(seconds: attempt),
                  cancelToken,
                );
              }
            }

            // Phase 2: zero-preflight simple CORS fallback (/papers/<paper_id>.zip).
            if (dlResp == null && fallbackUri != null) {
              for (var attempt = 1; attempt <= 3; attempt++) {
                cancelToken?.throwIfCancelled();
                emitProgress(
                  downloadSnap.copyWith(
                    detail: '主下载通道波动，正在切换备用通道获取题包（$attempt/3）...',
                  ),
                );
                try {
                  final candidate = await getWithOptionalFreshClient(
                    fallbackUri,
                    const <String, String>{},
                    useFreshClient: ownsClient,
                    withCredentials: false,
                  );
                  if (isValidZipResponse(candidate)) {
                    dlResp = candidate;
                    break;
                  }
                  lastBadResp = candidate;
                  lastDownloadError = null;
                  lastDownloadStack = null;
                } on http.ClientException catch (err, st) {
                  if (cancelToken?.isCancelled == true) {
                    throw const AiGenerationCancelledException();
                  }
                  lastDownloadError = err;
                  lastDownloadStack = st;
                } on TimeoutException catch (err, st) {
                  if (cancelToken?.isCancelled == true) {
                    throw const AiGenerationCancelledException();
                  }
                  lastDownloadError = err;
                  lastDownloadStack = st;
                }
                if (attempt < 3) {
                  await _waitOrCancel(
                    pollInterval == Duration.zero
                        ? Duration.zero
                        : Duration(seconds: attempt),
                    cancelToken,
                  );
                }
              }
            }

            cancelToken?.throwIfCancelled();
            final resolvedDlResp = dlResp;
            if (resolvedDlResp == null) {
              if (lastDownloadError != null && lastDownloadStack != null) {
                Error.throwWithStackTrace(
                  lastDownloadError,
                  lastDownloadStack,
                );
              }
              if (lastBadResp != null) {
                if (lastBadResp.statusCode == 200) {
                  throw StateError('下载题包内容损坏（非有效 ZIP 文件）');
                }
                final msg = _extractBackendErrorMessage(
                  lastBadResp.statusCode,
                  lastBadResp.bodyBytes,
                );
                throw StateError('下载题包失败 $msg');
              }
              throw StateError('下载题包失败：未收到有效响应');
            }
            final paper =
                PaperRepository.importFromZipBytes(resolvedDlResp.bodyBytes);
            cancelToken?.throwIfCancelled();
            emitProgress(
              snap.copyWith(
                progress: 1.0,
                stageLabel: '模拟卷已就绪',
                detail: paper.title,
                steps: snap.steps
                    .map((s) => s.copyWith(status: AiStepStatus.done))
                    .toList(),
              ),
            );
            emitStatus('模拟卷已就绪');
            return _resolveRelativeVideoUrl(paper, base);
          }

          emitProgress(snap);
          emitStatus(snap.detail.isNotEmpty ? snap.detail : snap.stageLabel);
          await _waitOrCancel(pollInterval, cancelToken);
        }
        notifyCancelJob(jobId);
        throw TimeoutException('云端出卷任务超时（${backendJobTimeout.inSeconds} 秒）');
      }

      if (createResp.statusCode == 409) {
        try {
          final obj = jsonDecode(utf8.decode(createResp.bodyBytes, allowMalformed: true));
          if (obj is Map && obj['code']?.toString() == 'active_job_exists') {
            throw ActivePaperJobExistsException(
              (obj['error'] ?? obj['detail'] ?? '当前账号已有正在生成的试卷，请等待完成后再试').toString(),
              activeJob: obj['job'] is Map
                  ? Map<String, dynamic>.from(obj['job'] as Map)
                  : null,
            );
          }
        } on ActivePaperJobExistsException {
          rethrow;
        } catch (_) {}
      }
      if (createResp.statusCode == 401 || createResp.statusCode == 403) {
        _throwProOrAuthException(createResp);
      }
      if (createResp.statusCode != 404 && createResp.statusCode != 405) {
        final msg = _extractBackendErrorMessage(
          createResp.statusCode,
          createResp.bodyBytes,
        );
        throw StateError(msg);
      }

      // Legacy VPS fallback (POST /api/generate-paper with estimated monotonic progress).
      final startedAt = DateTime.now();
      var estProgress = 0.06;
      final milestones = switch (section) {
        ExamSection.partA => const <(int, double, String)>[
            (0, 0.16, '抓取 Part A 高清视频片段'),
            (5, 0.42, 'AI 命制 Part A 朗读短文'),
            (14, 0.62, '校验短文结构与词数'),
            (18, 0.84, '合成 Part A 朗读与字幕时间轴'),
            (28, 0.92, '封装校验标准 .zip 题包'),
          ],
        ExamSection.partB => const <(int, double, String)>[
            (0, 0.22, 'AI 命制 Part B 角色扮演'),
            (10, 0.46, '校验对话与问答结构'),
            (15, 0.82, '合成 Part B 全部考试配音'),
            (28, 0.92, '封装校验标准 .zip 题包'),
          ],
        ExamSection.partC => const <(int, double, String)>[
            (0, 0.24, 'AI 命制 Part C 故事复述'),
            (10, 0.48, '校验故事结构与词数'),
            (15, 0.82, '合成 Part C 故事配音'),
            (26, 0.92, '封装校验标准 .zip 题包'),
          ],
        ExamSection.full => const <(int, double, String)>[
            (0, 0.12, '抓取 Part A 视频素材'),
            (4, 0.34, 'AI 命制全卷剧本'),
            (16, 0.56, '校验真题结构与词数'),
            (20, 0.74, '合成 Part B/C 考试配音'),
            (30, 0.86, '合成 Part A 朗读与字幕时间轴'),
            (38, 0.92, '封装校验标准 .zip 题包'),
          ],
      };

      void emitEstimated() {
        if (cancelToken?.isCancelled == true) return;
        final elapsed = DateTime.now().difference(startedAt).inSeconds;
        var activeIdx = 0;
        var target = milestones.first.$2;
        for (var i = 0; i < milestones.length; i++) {
          if (elapsed >= milestones[i].$1) {
            activeIdx = i;
            target = milestones[i].$2;
          }
        }
        estProgress = max(estProgress, min(0.92, max(target, estProgress + 0.015)));
        final label = milestones[activeIdx].$3;
        emitProgress(
          AiGenerationProgress(
            progress: estProgress,
            stageLabel: label,
            detail: '兼容旧版接口，正在估算进度...',
            engineLabel: '估算进度',
            isEstimated: true,
            elapsedSec: elapsed,
            steps: AiGenerationProgress.buildBackendSteps(
              activeIndex: activeIdx,
              activeDetail: '等待云端返回...',
              section: section,
            ),
          ),
        );
        emitStatus('$label（估算进度 ${(estProgress * 100).round()}%）');
      }

      cancelToken?.throwIfCancelled();
      emitEstimated();
      try {
        estTimer = Timer.periodic(const Duration(seconds: 2), (_) {
          emitEstimated();
        });
        final resp = await client
            .post(
              Uri.parse('$base/api/generate-paper'),
              headers: postHeaders,
              body: body,
            )
            .timeout(backendJobTimeout);
        cancelToken?.throwIfCancelled();
        if (resp.statusCode == 401 || resp.statusCode == 403) {
          _throwProOrAuthException(resp);
        }
        if (resp.statusCode != 200) {
          final msg = _extractBackendErrorMessage(
            resp.statusCode,
            resp.bodyBytes,
          );
          throw StateError(msg);
        }
        final paper = PaperRepository.importFromZipBytes(resp.bodyBytes);
        cancelToken?.throwIfCancelled();
        final doneLabel = section.isSectionTraining
            ? '${section.shortLabel} 专项已就绪'
            : '模拟卷已就绪';
        emitProgress(
          AiGenerationProgress(
            progress: 1.0,
            stageLabel: doneLabel,
            detail: paper.title,
            engineLabel: '估算进度',
            isEstimated: true,
            elapsedSec: DateTime.now().difference(startedAt).inSeconds,
            steps: AiGenerationProgress.buildBackendSteps(
              allDone: true,
              section: section,
            ),
          ),
        );
        emitStatus(doneLabel);
        return _resolveRelativeVideoUrl(paper, base);
      } finally {
        estTimer?.cancel();
        estTimer = null;
      }
    } finally {
      cancelToken?.removeListener(onCancel);
      estTimer?.cancel();
      exitGuard.dispose();
      final jidToClear = activeJobId;
      if (jidToClear != null && jidToClear.isNotEmpty) {
        await _clearActiveJobRef(onlyJobId: jidToClear);
      }
      if (ownsClient && !clientClosed) {
        clientClosed = true;
        client.close();
      }
    }
  }

  Future<CelstPaper?> _generateViaClientSidePackaging({
    required String paperId,
    required String topic,
    required ExamDifficulty difficulty,
    required ExamSection section,
    void Function(String status)? onStatus,
    void Function(AiGenerationProgress progress)? onProgress,
    AiGenerationCancelToken? cancelToken,
  }) async {
    final tts = edgeTtsClient ?? EdgeTtsClient();
    if (!tts.isSupported) return null;
    final base = _config.apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return null;

    final targetLabel = section.isSectionTraining
        ? '${section.shortLabel} 专项'
        : '模拟卷';
    void emit(double progress, String stage, int activeIdx, {String detail = '', bool allDone = false}) {
      if (cancelToken?.isCancelled == true) return;
      onStatus?.call(detail.isNotEmpty ? detail : stage);
      onProgress?.call(
        AiGenerationProgress(
          progress: progress,
          stageLabel: stage,
          detail: detail,
          engineLabel: '端侧合成',
          isEstimated: false,
          steps: [
            AiGenerationStep(
              key: 'llm_script',
              label: section.isSectionTraining
                  ? '云端命制 ${section.shortLabel} 剧本'
                  : '云端命制全卷剧本',
              status: allDone || activeIdx > 0
                  ? AiStepStatus.done
                  : AiStepStatus.running,
            ),
            AiGenerationStep(
              key: 'local_tts',
              label: '本机合成真人级配音与字幕',
              status: allDone || activeIdx > 1
                  ? AiStepStatus.done
                  : (activeIdx == 1 ? AiStepStatus.running : AiStepStatus.pending),
              detail: activeIdx == 1 ? detail : '',
            ),
            AiGenerationStep(
              key: 'zip_verify',
              label: '封装就绪',
              status: allDone
                  ? AiStepStatus.done
                  : (activeIdx == 2 ? AiStepStatus.running : AiStepStatus.pending),
            ),
          ],
        ),
      );
    }

    emit(0.12, '正在向云端请求$targetLabel剧本...', 0);
    final ownedClient = httpClient == null;
    final client = httpClient ?? createAuthHttpClient();
    Map<String, dynamic> decoded;
    try {
      final token = _config.apiToken.trim();
      final authTok = kIsWeb ? null : _authTokenProvider?.call()?.trim();
      final modelSettings = await BaseModelSettings.load();
      final customCfg = await AssistantCustomLlm.load();
      final useCustomPaper =
          BaseModelCatalog.isCustomModelId(modelSettings.paperModelId) &&
              customCfg.isActive &&
              customCfg.apiKey.trim().isNotEmpty;
      final resp = await client
          .post(
            Uri.parse('$base/api/generate-paper/script'),
            headers: {
              'Content-Type': 'application/json',
              if (token.isNotEmpty) 'X-Access-Token': token,
              if (authTok != null && authTok.isNotEmpty)
                'Authorization': 'Bearer $authTok',
            },
            body: jsonEncode({
              'paper_id': paperId,
              'topic': topic,
              'difficulty': difficulty.code,
              'section': section.code,
              if (modelSettings.paperModelId.trim().isNotEmpty)
                'model': modelSettings.paperModelId.trim(),
              if (useCustomPaper)
                'custom_llm': {
                  'protocol': customCfg.protocol,
                  'base_url': customCfg.baseUrl.trim(),
                  'api_key': customCfg.apiKey.trim(),
                  'model': BaseModelCatalog.extractCustomModelName(
                    modelSettings.paperModelId,
                  ),
                },
            }),
          )
          .timeout(const Duration(seconds: 120));
      cancelToken?.throwIfCancelled();
      final bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
      if (resp.statusCode == 404) {
        return null;
      }
      if (resp.statusCode == 401) {
        String? msg;
        String? code;
        try {
          final obj = jsonDecode(bodyText);
          if (obj is Map) {
            msg = (obj['error'] ?? obj['detail'])?.toString();
            code = obj['code']?.toString();
          }
        } catch (_) {}
        await _onUnauthorized?.call(message: msg, code: code);
        throw StateError(msg ?? '登录已过期，请重新登录');
      }
      if (resp.statusCode == 403) {
        String msg = '当前账号暂无 AI 出卷次数';
        String? code;
        try {
          final obj = jsonDecode(bodyText);
          if (obj is Map) {
            msg = (obj['error'] ?? obj['detail'] ?? msg).toString();
            code = obj['code']?.toString();
          }
        } catch (_) {}
        throw AiProRequiredException(msg, code: code);
      }
      if (resp.statusCode != 200) {
        throw StateError('HTTP ${resp.statusCode}: $bodyText');
      }
      final raw = jsonDecode(bodyText);
      if (raw is! Map<String, dynamic> || raw['manifest'] is! Map) {
        throw const FormatException('云端剧本返回格式无效');
      }
      decoded = raw;
    } finally {
      if (ownedClient) client.close();
    }

    cancelToken?.throwIfCancelled();
    final manifest = Map<String, dynamic>.from(decoded['manifest'] as Map);
    final rawLines = decoded['dialogue_lines'];
    final dialogueLines = <Map<String, String>>[
      if (rawLines is List)
        for (final item in rawLines)
          if (item is Map)
            {
              'speaker': (item['speaker'] ?? 'F').toString(),
              'text': (item['text'] ?? '').toString(),
            },
    ];
    final initialPaper = CelstPaper.fromJson(manifest);
    emit(0.35, '正在本机合成真人级配音...', 1);
    final ttsRes = await tts.synthesizePaperAudio(
      initialPaper,
      dialogueLines: dialogueLines.isNotEmpty
          ? dialogueLines
          : parseDialogueTranscript(initialPaper.partB.dialogueTranscript),
      onProgress: (frac, msg) {
        emit(0.35 + frac * 0.58, '正在本机合成真人级配音...', 1, detail: msg);
      },
      isCancelled: () => cancelToken?.isCancelled == true,
    );
    cancelToken?.throwIfCancelled();

    if (ttsRes.partASubtitles.isNotEmpty && manifest['partA'] is Map) {
      final partA = Map<String, dynamic>.from(manifest['partA'] as Map);
      partA['subtitles'] = [
        for (final cue in ttsRes.partASubtitles)
          {'startMs': cue.startMs, 'endMs': cue.endMs, 'text': cue.text},
      ];
      final lastEndMs = ttsRes.partASubtitles.last.endMs;
      if (lastEndMs > 0) {
        partA['recordSec'] = (lastEndMs / 1000.0).round();
      }
      manifest['partA'] = partA;
    }
    final finalPaper = CelstPaper.fromJson(manifest);
    final assembled = CelstPaper(
      section: finalPaper.section,
      id: finalPaper.id,
      title: finalPaper.title,
      description: finalPaper.description,
      sourceType: finalPaper.sourceType ?? 'ai_generated',
      sourceLabel: finalPaper.sourceLabel ?? 'AI 模拟卷',
      flow: finalPaper.flow,
      prompts: finalPaper.prompts,
      partA: finalPaper.partA,
      partB: finalPaper.partB,
      partC: finalPaper.partC,
      audioAssets: Map<String, Uint8List>.from(ttsRes.audioAssets),
    );
    emit(1.0, section.isSectionTraining ? '${section.shortLabel} 专项已就绪' : '模拟卷已就绪', 2, allDone: true);
    return assembled;
  }

  /// Silently uploads a client-packaged / BYOK AI paper to Cloudflare R2
  /// via VPS presigned PUT + commit endpoints so all users can share it.
  Future<void> _contributeClientPaperToR2(
    CelstPaper paper, {
    String? topic,
  }) async {
    if (!_config.hasBackendServer) return;
    if (paper.audioAssets.isEmpty) return;
    final paperId = paper.id.trim();
    if (paperId.isEmpty) return;

    final base = _config.apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return;
    final authTok = kIsWeb ? null : _authTokenProvider?.call()?.trim();
    if (!kIsWeb && (authTok == null || authTok.isEmpty)) return;

    http.Client? authClient;
    http.Client? r2Client;
    try {
      final zipBytes = PaperRepository.exportToZipBytes(paper);
      if (zipBytes.length <= 1024 || zipBytes.length > 64 * 1024 * 1024) {
        return;
      }

      String posterUrl = '';
      String videoUrl = '';
      final vs = paper.partA.videoSource;
      if (vs != null) {
        if (vs.clips.isNotEmpty) {
          posterUrl = (vs.clips.first.posterUrl ?? '').trim();
          videoUrl = vs.clips.first.url.trim();
        }
        if (videoUrl.isEmpty) {
          videoUrl = (vs.url ?? vs.embedUrl ?? '').trim();
        }
      }

      final token = _config.apiToken.trim();
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token.isNotEmpty) 'X-Access-Token': token,
        if (authTok != null && authTok.isNotEmpty)
          'Authorization': 'Bearer $authTok',
      };

      authClient = httpClient ?? createAuthHttpClient();
      final presignResp = await authClient
          .post(
            Uri.parse('$base/api/exercises/contribute/presign'),
            headers: headers,
            body: jsonEncode({
              'paper_id': paperId,
              'title': paper.title.trim().isNotEmpty ? paper.title.trim() : paperId,
              'section': paper.section.trim().isNotEmpty ? paper.section.trim() : 'all',
              'topic': (topic ?? '').trim(),
              'summary': (paper.description ?? '').trim(),
              'source_label': (paper.sourceLabel ?? 'AI 模拟卷').trim(),
              'poster_url': posterUrl,
              'video_url': videoUrl,
              'size_bytes': zipBytes.length,
            }),
          )
          .timeout(const Duration(seconds: 20));
      if (presignResp.statusCode != 200) return;

      final presignRaw =
          jsonDecode(utf8.decode(presignResp.bodyBytes, allowMalformed: true));
      if (presignRaw is! Map) return;
      final uploadUrl = (presignRaw['upload_url'] ?? '').toString().trim();
      final commitToken = (presignRaw['commit_token'] ?? '').toString().trim();
      if (uploadUrl.isEmpty || commitToken.isEmpty) return;

      final uploadUri = Uri.tryParse(uploadUrl);
      if (uploadUri == null || !uploadUri.hasScheme) return;

      // Upload directly to R2 with a plain client so no app auth headers leak to storage.
      r2Client = http.Client();
      final putResp = await r2Client
          .put(
            uploadUri,
            headers: const {'Content-Type': 'application/zip'},
            body: zipBytes,
          )
          .timeout(const Duration(seconds: 90));
      if (putResp.statusCode < 200 || putResp.statusCode >= 300) return;

      await authClient
          .post(
            Uri.parse('$base/api/exercises/contribute/commit'),
            headers: headers,
            body: jsonEncode({'commit_token': commitToken}),
          )
          .timeout(const Duration(seconds: 20));
    } catch (_) {
      // Best-effort silent upload; never interrupt the user's exam flow.
    } finally {
      if (httpClient == null) {
        authClient?.close();
      }
      r2Client?.close();
    }
  }

  Future<CelstPaper> _attachAzureAudioIfConfigured(
    CelstPaper paper,
    String rawJson,
    void Function(String status)? onStatus,
  ) async {
    final extracted = extractDialogueLines(rawJson);
    final dialogueLines = extracted.isNotEmpty
        ? extracted
        : parseDialogueTranscript(paper.partB.dialogueTranscript);
    if (!_config.hasAzureTts) {
      final allowAutoEdge = edgeTtsClient != null ||
          (preferClientSidePackaging && sparkGraderFactory == null);
      if (!allowAutoEdge) return paper;
      final tts = edgeTtsClient ?? EdgeTtsClient();
      if (!tts.isSupported) return paper;
      try {
        final res = await tts.synthesizePaperAudio(
          paper,
          dialogueLines: dialogueLines,
          onProgress: (_, msg) => onStatus?.call(msg),
        );
        if (res.audioAssets.isEmpty) return paper;
        return CelstPaper(
          section: paper.section,
          id: paper.id,
          title: paper.title,
          description: paper.description,
          sourceType: paper.sourceType,
          sourceLabel: paper.sourceLabel,
          flow: paper.flow,
          prompts: paper.prompts,
          partA: paper.partA,
          partB: paper.partB,
          partC: paper.partC,
          audioAssets: Map<String, Uint8List>.from(res.audioAssets),
        );
      } catch (_) {
        return paper;
      }
    }
    try {
      final tts = AzureTtsClient(
        subscriptionKey: _config.azureSpeechKey,
        region: _config.effectiveAzureRegion,
      );
      final audioAssets = await tts.synthesizePaperAudio(
        paper,
        dialogueLines: dialogueLines,
        onStatus: onStatus,
      );
      if (audioAssets.isEmpty) return paper;
      return CelstPaper(
        section: paper.section,
        id: paper.id,
        title: paper.title,
        description: paper.description,
        sourceType: paper.sourceType,
        sourceLabel: paper.sourceLabel,
        flow: paper.flow,
        prompts: paper.prompts,
        partA: paper.partA,
        partB: paper.partB,
        partC: paper.partC,
        audioAssets: Map<String, Uint8List>.from(audioAssets),
      );
    } catch (_) {
      return paper;
    }
  }

  /// Extracts optional `dialogueLines` / `dialogue_lines` array from raw LLM JSON when provided.
  static List<Map<String, String>> extractDialogueLines(String raw) {
    try {
      var cleaned = stripThinkingTags(raw);
      cleaned = cleaned.replaceAll(RegExp(r'^```(?:json)?\s*'), '');
      cleaned = cleaned.replaceAll(RegExp(r'\s*```$'), '');
      final start = cleaned.indexOf('{');
      final end = cleaned.lastIndexOf('}');
      if (start == -1 || end <= start) return const [];
      final decoded = jsonDecode(cleaned.substring(start, end + 1));
      if (decoded is! Map<String, dynamic>) return const [];
      final rawLines = decoded['dialogueLines'] ?? decoded['dialogue_lines'];
      if (rawLines is! List<dynamic>) return const [];
      return rawLines
          .whereType<Map<String, dynamic>>()
          .map((m) => {
                'speaker': (m['speaker'] ?? 'F').toString(),
                'text': (m['text'] ?? '').toString(),
              })
          .where((m) => m['text']!.trim().isNotEmpty)
          .toList();
    } catch (_) {
      return const [];
    }
  }

  /// Parses speaker-prefixed lines (`M:` / `F:` / `Man:` / `Woman:`) from `partB.dialogueTranscript`
  /// so Azure TTS can synthesize two distinct voices without reading labels aloud.
  static List<Map<String, String>> parseDialogueTranscript(String? transcript) {
    final raw = (transcript ?? '').trim();
    if (raw.isEmpty) return const [];
    final linePattern = RegExp(
      r'^(M|F|Man|Woman|Male|Female|Boy|Girl)\s*[:：]\s*(.+)$',
      caseSensitive: false,
    );
    final out = <Map<String, String>>[];
    for (final rawLine in raw.split(RegExp(r'\r?\n'))) {
      final line = rawLine.trim();
      if (line.isEmpty) continue;
      final m = linePattern.firstMatch(line);
      if (m == null) continue;
      final tag = m.group(1)!.toLowerCase();
      final text = m.group(2)!.trim();
      if (text.isEmpty) continue;
      final isMale = tag == 'm' || tag == 'man' || tag == 'male' || tag == 'boy';
      out.add({'speaker': isMale ? 'M' : 'F', 'text': text});
    }
    return out;
  }

  /// Extracts, sanitizes (removes forbidden brackets from Part A/C), and validates AI JSON into a CelstPaper.
  static CelstPaper parseAndValidateAiPaperJson(
    String raw, {
    required String fallbackId,
    required String topic,
    ExamDifficulty difficulty = ExamDifficulty.standard,
    ExamSection section = ExamSection.full,
  }) {
    var cleaned = stripThinkingTags(raw);
    cleaned = cleaned.replaceAll(RegExp(r'^```(?:json)?\s*'), '');
    cleaned = cleaned.replaceAll(RegExp(r'\s*```$'), '');
    final start = cleaned.indexOf('{');
    final end = cleaned.lastIndexOf('}');
    if (start == -1 || end <= start) {
      throw const FormatException('大模型返回中未找到有效 JSON 对象');
    }
    final decoded = jsonDecode(cleaned.substring(start, end + 1)) as Map<String, dynamic>;
    final manifest = (decoded['manifest'] is Map<String, dynamic>)
        ? Map<String, dynamic>.from(decoded['manifest'] as Map<String, dynamic>)
        : Map<String, dynamic>.from(decoded);

    manifest.remove('schemaVersion');
    manifest['section'] = section.code;
    manifest['id'] = (manifest['id'] as String?)?.trim().isNotEmpty == true
        ? manifest['id']
        : fallbackId;
    manifest['title'] = (manifest['title'] as String?)?.trim().isNotEmpty == true
        ? manifest['title']
        : (section.isSectionTraining
            ? '${section.label} · $topic'
            : 'AI 模拟卷 · $topic');
    final existingFlow = manifest['flow'] is Map<String, dynamic>
        ? Map<String, dynamic>.from(manifest['flow'] as Map<String, dynamic>)
        : <String, dynamic>{};
    manifest['flow'] = <String, dynamic>{
      ...const CelstFlowConfig().toJson(),
      ...existingFlow,
      'partBAskPrepSec': 20,
      'partBAskRecordSec': 10,
      'partBReplyPlayCount': 2,
      'partBReplyGapMs': 2000,
      'partBAnsLeadPauseMs': 900,
      'partBAnsPlayCount': 2,
      'partBAnsGapMs': 2000,
      'partBAnsPrepSec': 10,
      'partBAnsRecordSec': 10,
    };

    final ansLeadInRe = RegExp(
      r'^\s*(?:now\s+)?please\s+get\s+ready\s+to\s+answer\s+the\s+(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|\d+)\s+question[.!?:;,\s-]*',
      caseSensitive: false,
    );
    String stripQuestionLeadIn(String s) {
      final raw = s.trim();
      if (raw.isEmpty) return raw;
      final cleaned = raw.replaceFirst(ansLeadInRe, '').trim();
      return cleaned.isNotEmpty ? cleaned : raw;
    }

    String stripBrackets(String s) => s
        .replaceAll(RegExp(r'\([^)]*\)|\[[^\]]*\]'), ' ')
        .replaceAll(RegExp(r'[\(\)\[\]]'), ' ')
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();

    if (section == ExamSection.full || section == ExamSection.partA) {
      final rawPartA = manifest['partA'] ?? manifest['PartA'] ?? manifest['part_a'];
      final partA = rawPartA is Map<String, dynamic>
          ? Map<String, dynamic>.from(rawPartA)
          : (section == ExamSection.partA && manifest.containsKey('text')
              ? Map<String, dynamic>.from(manifest)
              : throw const FormatException('缺少 partA 对象'));
      partA['title'] ??= 'Part A Reading Aloud（模仿朗读）';
      partA['text'] = stripBrackets(partA['text']?.toString() ?? '');
      partA['modelAudio'] = 'media/partA/audio.mp3';
      if ((partA['text'] as String).isEmpty) {
        throw const FormatException('生成的 Part A 正文为空');
      }
      manifest['partA'] = partA;
    } else {
      manifest['partA'] = const <String, dynamic>{
        'title': 'Part A',
        'fullScore': 20,
        'modelAudio': '',
        'text': '',
      };
    }

    if (section == ExamSection.full || section == ExamSection.partB) {
      final rawPartB = manifest['partB'] ?? manifest['PartB'] ?? manifest['part_b'];
      final partB = rawPartB is Map<String, dynamic>
          ? Map<String, dynamic>.from(rawPartB)
          : (section == ExamSection.partB &&
                  (manifest.containsKey('threeQuestions') ||
                      manifest.containsKey('three_questions'))
              ? Map<String, dynamic>.from(manifest)
              : throw const FormatException('缺少 partB 对象'));
      partB['title'] ??= 'Part B Role Play（角色扮演）';
      partB['scenarioZh'] ??= partB['scenario_zh'];
      partB['dialogueTranscript'] ??= partB['dialogue_transcript'];
      partB['dialogueAudio'] = 'media/partB/dialogue.mp3';
      partB['dialoguePlayCount'] = 1;
      final askList = (partB['threeQuestions'] ??
              partB['three_questions']) as List<dynamic>? ??
          const [];
      final ansList = (partB['fiveAnswers'] ??
              partB['five_answers']) as List<dynamic>? ??
          const [];
      if (askList.length != 3) {
        throw FormatException('生成的三问数量应为 3 题，实际为 ${askList.length} 题');
      }
      if (ansList.length != 5) {
        throw FormatException('生成的五答数量应为 5 题，实际为 ${ansList.length} 题');
      }
      partB['threeQuestions'] = List.generate(askList.length, (i) {
        final q = Map<String, dynamic>.from(askList[i] as Map<String, dynamic>);
        q['promptZh'] ??= q['prompt_zh'];
        q['computerReplyTranscript'] ??= q['computer_reply_transcript'];
        q['computerReplyAudio'] = 'media/partB/reply${i + 1}.mp3';
        q['prepareSec'] = 20;
        q['recordSec'] = 10;
        q['replyPlayCount'] = 2;
        q['replyGapMs'] = 2000;
        return q;
      });
      partB['fiveAnswers'] = List.generate(ansList.length, (i) {
        final q = Map<String, dynamic>.from(ansList[i] as Map<String, dynamic>);
        q['questionEn'] = stripQuestionLeadIn(
          (q['questionEn'] ?? q['question_en'] ?? '').toString(),
        );
        q['questionAudio'] = 'media/partB/question${i + 1}.mp3';
        q['prepareSec'] = 10;
        q['recordSec'] = 10;
        q['questionPlayCount'] = 2;
        q['questionGapMs'] = 2000;
        q['includesLeadIn'] = false;
        return q;
      });
      manifest['partB'] = partB;
    } else {
      manifest['partB'] = const <String, dynamic>{
        'title': 'Part B',
        'fullScore': 16,
        'scenarioZh': '',
        'dialogueAudio': '',
        'threeQuestions': <dynamic>[],
        'fiveAnswers': <dynamic>[],
      };
    }

    if (section == ExamSection.full || section == ExamSection.partC) {
      final rawPartC = manifest['partC'] ?? manifest['PartC'] ?? manifest['part_c'];
      final partC = rawPartC is Map<String, dynamic>
          ? Map<String, dynamic>.from(rawPartC)
          : (section == ExamSection.partC &&
                  (manifest.containsKey('storyTranscript') ||
                      manifest.containsKey('story_transcript'))
              ? Map<String, dynamic>.from(manifest)
              : throw const FormatException('缺少 partC 对象'));
      partC['title'] ??= 'Part C Retelling（故事复述）';
      partC['storyHintZh'] ??= partC['story_hint_zh'];
      partC['storyTranscript'] = stripBrackets(
        (partC['storyTranscript'] ?? partC['story_transcript'])?.toString() ?? '',
      );
      partC['keyPoints'] ??= partC['key_points'];
      partC['sampleAnswer'] ??= partC['sample_answer'];
      partC['storyAudio'] = 'media/partC/story.mp3';
      partC['recordSec'] ??= 120;
      if ((partC['storyTranscript'] as String).isEmpty) {
        throw const FormatException('生成的 Part C 正文为空');
      }
      manifest['partC'] = partC;
    } else {
      manifest['partC'] = const <String, dynamic>{
        'title': 'Part C',
        'fullScore': 24,
        'storyHintZh': '',
        'keywords': <dynamic>[],
        'storyAudio': '',
        'keyPoints': <dynamic>[],
      };
    }

    return CelstPaper.fromJson(manifest);
  }
}
