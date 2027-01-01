import 'dart:convert';

import 'package:http/http.dart' as http;

class SparkGradeResult {
  final double score;
  final List<String> keyPointsHit;
  final List<String> keyPointsMissed;
  final String feedback;

  const SparkGradeResult({
    required this.score,
    required this.keyPointsHit,
    required this.keyPointsMissed,
    required this.feedback,
  });
}

/// Normalizes an `ak-...` API key for `Authorization: Bearer ...` headers,
/// stripping whitespace and any accidental leading `Bearer ` prefix.
String normalizeSparkBearerToken(String rawKey) {
  var token = rawKey.trim();
  if (token.toLowerCase().startsWith('bearer ')) {
    token = token.substring(7).trim();
  }
  return token;
}

/// Removes `<think>...</think>` blocks (and any stray unclosed leading `<think>`)
/// before extracting JSON from reasoning-capable model outputs.
String stripThinkingTags(String raw) {
  return raw
      .replaceAll(RegExp(r'<think>[\s\S]*?</think>', caseSensitive: false), '')
      .replaceAll(RegExp(r'<think>[\s\S]*?(?=\{)', caseSensitive: false), '')
      .trim();
}

/// Parses a grading JSON payload returned by Spark-X2.6-4B or future
/// OpenAI-compatible models, stripping `<think>` blocks and markdown fences.
SparkGradeResult parseSparkGradeJson(
  String raw, {
  required double fullScore,
  required List<String> keyPoints,
  bool throwOnInvalid = false,
}) {
  var cleaned = stripThinkingTags(raw);
  cleaned = cleaned.replaceAll(RegExp(r'^```(?:json)?\s*', caseSensitive: false), '');
  cleaned = cleaned.replaceAll(RegExp(r'\s*```$'), '');

  final start = cleaned.indexOf('{');
  final end = cleaned.lastIndexOf('}');
  if (start != -1 && end > start) {
    try {
      final obj = jsonDecode(cleaned.substring(start, end + 1)) as Map<String, dynamic>;
      final rawScore = (obj['score'] as num?)?.toDouble() ?? 0;
      final clamped = ((rawScore.clamp(0.0, fullScore)) * 2).round() / 2.0;
      return SparkGradeResult(
        score: clamped,
        keyPointsHit: (obj['hit'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        keyPointsMissed: (obj['missed'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        feedback: obj['feedback']?.toString() ?? '已按要点完成评估',
      );
    } catch (_) {
      if (throwOnInvalid) {
        throw StateError('大模型判分返回格式异常');
      }
    }
  }
  if (throwOnInvalid) {
    throw StateError('大模型判分返回格式异常');
  }
  return SparkGradeResult(
    score: 0,
    keyPointsHit: const [],
    keyPointsMissed: keyPoints,
    feedback: '模型返回格式异常：$raw',
  );
}

/// Builds a unified CELST rubric prompt for open-ended grading across
/// Spark-X2.6-4B and future OpenAI-compatible models.
String buildCelstOpenRubricPrompt({
  required String taskType,
  required String prompt,
  required String studentTranscript,
  required List<String> keyPoints,
  required double fullScore,
  String referenceAnswer = '',
}) {
  final sampleScore = fullScore <= 2.5 ? '2.0' : '18.5';
  final transcriptText =
      studentTranscript.trim().isEmpty ? '(空，未检测到作答)' : studentTranscript;

  final String taskRule;
  if (taskType.contains('提问')) {
    taskRule = '''
评分细则（Part B 角色扮演-三问，满分 $fullScore，整板块三问共 6 分 + 五答共 10 分 = 16 分）：
- 本题严格按「语言 1.0 分 + 信息 1.0 分」拆分评判，最小计分刻度 0.5：
  1) 语言维度（1.0 分）：语法、选词正确，疑问句型结构完整。高频失分点：疑问句型错误、语序错误、时态错误、人称和数错误、语法结构不完整。
  2) 信息维度（1.0 分）：完整传递中文提示中的所有信息要素。高频失分点：疑问词后名词漏译、频率词漏译、选择疑问句选项漏译、修饰成分漏译。
- 语义准确且语法正确给满分 $fullScore；任一维度轻微瑕疵扣 0.5；明显失分按维度各扣 0.5~1.0；答非所问、未作答或完全无法理解给 0.0；
- 参考答案中以 " / " 分隔的多个句子为等价问法，命中任一或语义等价即可；
- 下方「参考关键词」仅是多个等价表达的词池，绝不要求全部命中；
- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差。''';
  } else if (taskType.contains('回答')) {
    taskRule = '''
评分细则（Part B 角色扮演-五答，满分 $fullScore，整板块三问共 6 分 + 五答共 10 分 = 16 分）：
- 本题严格按「语言 1.0 分 + 信息 1.0 分」拆分评判，最小计分刻度 0.5：
  1) 语言维度（1.0 分）：语法、选词不影响信息理解。高频失分点：人称和数错误、语序错误、语法结构不完整、语音错误。简短回答（如 "For two years." / "A friend."）同样满分，不要求完整长句。
  2) 信息维度（1.0 分）：准确抓取并传递计算机回答中的关键信息。高频失分点：信息抓取错误、笔记方法不当导致漏听、无法还原信息、听不懂提问。
- 信息准确且语法不影响理解给满分 $fullScore；任一维度轻微瑕疵扣 0.5；仅答出部分关键信息或表达有明显错误给 0.5~1.0；答非所问、未作答或核心信息错误给 0.0；
- 参考答案中以 " / " 分隔的多个句子为等价表达，命中任一或语义等价即可；
- 下方「参考关键词」仅是多个等价表达的词池，绝不要求全部命中；
- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差。''';
  } else {
    taskRule = '''
评分细则（$taskType，满分 $fullScore）：
- 按要点覆盖（约 60%）与语言表达/连贯性（约 40%）综合给分，最小计分刻度 0.5；
- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差；
- 若核心情节与参考答案一致，即使换用同义表达也应正常给分。''';
  }

  return '''
你是广东高考英语听说考试（CELST）阅卷老师。请按以下评分标准为考生转写回答打分，并只输出一个合法 JSON 对象（不要包含 Markdown 代码块或多余说明）。
题型: $taskType
题目要求: $prompt
满分: $fullScore
参考答案（等价表达以 " / " 分隔）: $referenceAnswer
参考关键词（仅作词池参考，勿机械要求全部命中）: ${jsonEncode(keyPoints)}
考生语音转写: $transcriptText

评分铁律：若考生语音转写为空、仅含无意义噪音/标点或未作答，必须严格给 0.0 分（score 必须为 0，hit 必须为空数组）。

$taskRule

输出格式（严格 JSON，分值按 0.5 刻度）:
{"score": $sampleScore, "hit": ["命中的要点"], "missed": ["遗漏的要点"], "feedback": "一句简短中文语法与改进建议"}
''';
}

/// Calls iFlytek Xingchen MaaS OpenAI-compatible HTTP endpoint for Spark-X2.6-4B
/// (`https://maas-api.cn-huabei-1.xf-yun.com/v2`, model `spark-x2.6-4b`) using an `ak-` API key
/// injected via Secrets (`--dart-define`) or runtime config (Spark-X2.6-4B on backend).
class XfSparkGrader {
  static const String defaultBaseUrl = 'https://maas-api.cn-huabei-1.xf-yun.com/v2';
  static const String defaultModel = 'spark-x2.6-4b';
  static const int defaultMaxTokens = 8192;

  static const String _envApiKey = String.fromEnvironment('SPARK_API_KEY');
  static const String _envBaseUrl = String.fromEnvironment('SPARK_BASE_URL');
  static const String _envModel = String.fromEnvironment('SPARK_MODEL');

  static String get envApiKey => normalizeSparkBearerToken(_envApiKey);
  static String get envBaseUrl =>
      _envBaseUrl.trim().isEmpty ? defaultBaseUrl : _envBaseUrl.trim();
  static String get envModel =>
      _envModel.trim().isEmpty ? defaultModel : _envModel.trim();

  final String apiKey;
  final String baseUrl;
  final String model;
  final http.Client? httpClient;

  XfSparkGrader({
    String? apiKey,
    String? baseUrl,
    String? model,
    this.httpClient,
  })  : apiKey = normalizeSparkBearerToken(apiKey ?? envApiKey),
        baseUrl = (baseUrl == null || baseUrl.trim().isEmpty)
            ? envBaseUrl
            : baseUrl.trim(),
        model = (model == null || model.trim().isEmpty)
            ? envModel
            : model.trim();

  bool get isConfigured => apiKey.isNotEmpty;

  Uri buildEndpointUri() {
    var normalized = baseUrl.trim();
    while (normalized.endsWith('/')) {
      normalized = normalized.substring(0, normalized.length - 1);
    }
    if (!normalized.endsWith('/chat/completions')) {
      normalized = '$normalized/chat/completions';
    }
    return Uri.parse(normalized);
  }

  Map<String, dynamic> buildRequestPayload({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.1,
    int maxTokens = 1024,
  }) {
    final isSparkThinking = model.toLowerCase().contains('spark-x2') ||
        baseUrl.toLowerCase().contains('maas-api.cn-huabei-1.xf-yun.com');
    return {
      'model': model,
      'messages': [
        if (systemInstruction != null && systemInstruction.isNotEmpty)
          {'role': 'system', 'content': systemInstruction},
        {'role': 'user', 'content': prompt},
      ],
      'temperature': temperature,
      'max_tokens': maxTokens,
      'stream': false,
      if (isSparkThinking) 'enable_thinking': false,
    };
  }

  Future<String> generateJsonText({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    int maxTokens = defaultMaxTokens,
    Duration timeout = const Duration(seconds: 95),
  }) async {
    if (!isConfigured) {
      throw StateError(
        '未配置 Spark-X2.6-4B 密钥（请通过 Secrets / --dart-define 注入 SPARK_API_KEY）',
      );
    }

    final uri = buildEndpointUri();
    var payload = buildRequestPayload(
      prompt: prompt,
      systemInstruction: systemInstruction,
      temperature: temperature,
      maxTokens: maxTokens,
    );
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Authorization': 'Bearer ${normalizeSparkBearerToken(apiKey)}',
    };

    final ownedClient = httpClient == null;
    final client = httpClient ?? http.Client();
    try {
      var resp = await client
          .post(uri, headers: headers, body: jsonEncode(payload))
          .timeout(timeout);

      var bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
      if ((resp.statusCode == 400 || resp.statusCode == 404) &&
          model != model.toLowerCase()) {
        final lowerBody = bodyText.toLowerCase();
        if (lowerBody.contains('10404') ||
            lowerBody.contains('no category route') ||
            lowerBody.contains('model')) {
          payload = Map<String, dynamic>.from(payload)
            ..['model'] = model.toLowerCase();
          resp = await client
              .post(uri, headers: headers, body: jsonEncode(payload))
              .timeout(timeout);
          bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
        }
      }
      if ((resp.statusCode == 400 || resp.statusCode == 422) &&
          payload.containsKey('enable_thinking')) {
        payload = Map<String, dynamic>.from(payload)..remove('enable_thinking');
        resp = await client
            .post(uri, headers: headers, body: jsonEncode(payload))
            .timeout(timeout);
        bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
      }
      if (resp.statusCode != 200) {
        throw StateError('Spark-X2.6-4B 接口错误 (${resp.statusCode}): $bodyText');
      }

      var data = jsonDecode(bodyText) as Map<String, dynamic>;
      var choices = data['choices'] as List<dynamic>? ?? const [];
      if (choices.isEmpty) {
        throw StateError('Spark-X2.6-4B 未返回候选内容');
      }
      var choice0 = choices.first as Map<String, dynamic>;
      var message = choice0['message'] as Map<String, dynamic>?;
      var content = message?['content']?.toString() ?? '';
      var reasoning = (message?['reasoning_content'] ?? message?['reasoning'])
              ?.toString() ??
          '';
      if (stripThinkingTags(content).isEmpty &&
          (reasoning.isNotEmpty || content.toLowerCase().contains('<think>'))) {
        final altPayload = Map<String, dynamic>.from(payload)
          ..remove('enable_thinking')
          ..['thinking'] = const {'type': 'disabled'}
          ..['chat_template_kwargs'] = const {'enable_thinking': false};
        resp = await client
            .post(uri, headers: headers, body: jsonEncode(altPayload))
            .timeout(timeout);
        bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
        if (resp.statusCode == 200) {
          data = jsonDecode(bodyText) as Map<String, dynamic>;
          choices = data['choices'] as List<dynamic>? ?? const [];
          if (choices.isNotEmpty) {
            choice0 = choices.first as Map<String, dynamic>;
            message = choice0['message'] as Map<String, dynamic>?;
            content = message?['content']?.toString() ?? '';
            reasoning = (message?['reasoning_content'] ?? message?['reasoning'])
                    ?.toString() ??
                '';
          }
        }
      }
      if (stripThinkingTags(content).isEmpty) {
        final finishReason = choice0['finish_reason'];
        throw StateError(
          'Spark-X2.6-4B 返回内容为空 (finish_reason=$finishReason, reasoning_len=${reasoning.length})',
        );
      }
      return content;
    } finally {
      if (ownedClient) {
        client.close();
      }
    }
  }

  /// Reserved AI assistant chat channel backed by Spark-X2.6-4B.
  Future<String> chatAssistant({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    int maxTokens = 2048,
    Duration timeout = const Duration(seconds: 45),
  }) {
    return generateJsonText(
      prompt: prompt,
      systemInstruction: systemInstruction ??
          '你是 OpenCELST 广东高考英语听说学习助手，回答简洁、准确、友好。',
      temperature: temperature,
      maxTokens: maxTokens,
      timeout: timeout,
    );
  }

  Future<SparkGradeResult> gradeOpenAnswer({
    required String taskType,
    required String prompt,
    required String studentTranscript,
    required List<String> keyPoints,
    required double fullScore,
    String referenceAnswer = '',
  }) async {
    if (!RegExp(r'[A-Za-z0-9]').hasMatch(studentTranscript)) {
      return SparkGradeResult(
        score: 0.0,
        keyPointsHit: const [],
        keyPointsMissed: keyPoints,
        feedback: '未检测到朗读或有效语音，本题计 0 分',
      );
    }
    final rubric = buildCelstOpenRubricPrompt(
      taskType: taskType,
      prompt: prompt,
      studentTranscript: studentTranscript,
      keyPoints: keyPoints,
      fullScore: fullScore,
      referenceAnswer: referenceAnswer,
    );

    final raw = await generateJsonText(
      prompt: rubric,
      temperature: 0.1,
      maxTokens: 1024,
      timeout: const Duration(seconds: 35),
    );
    return parseSparkGradeJson(
      raw,
      fullScore: fullScore,
      keyPoints: keyPoints,
      throwOnInvalid: true,
    );
  }
}
