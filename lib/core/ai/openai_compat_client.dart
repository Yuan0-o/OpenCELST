import 'dart:convert';

import 'package:http/http.dart' as http;

import '../xfyun/xf_spark_grader.dart';

/// OpenAI-compatible REST client (DeepSeek, Zhipu GLM, SiliconFlow, Qwen, proxies, etc.)
/// for JSON paper generation and open-ended CELST grading.
class OpenAiCompatClient {
  static const String _envBaseUrl = String.fromEnvironment('LLM_BASE_URL');
  static const String _envApiKey = String.fromEnvironment('LLM_API_KEY');
  static const String _envModel = String.fromEnvironment('LLM_MODEL');

  static String get envBaseUrl => _envBaseUrl.trim();
  static String get envApiKey => _envApiKey.trim();
  static String get envModel => _envModel.trim();

  final String baseUrl;
  final String apiKey;
  final String model;

  const OpenAiCompatClient({
    required this.baseUrl,
    required this.apiKey,
    this.model = '',
  });

  String get effectiveModel =>
      model.trim().isEmpty ? 'deepseek-chat' : model.trim();

  bool get isConfigured =>
      baseUrl.trim().isNotEmpty && apiKey.trim().isNotEmpty;

  Uri _buildEndpointUri() {
    var normalized = baseUrl.trim();
    while (normalized.endsWith('/')) {
      normalized = normalized.substring(0, normalized.length - 1);
    }
    if (!normalized.endsWith('/chat/completions')) {
      normalized = '$normalized/chat/completions';
    }
    return Uri.parse(normalized);
  }

  Future<String> generateJsonText({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    Duration timeout = const Duration(seconds: 95),
  }) async {
    final uri = _buildEndpointUri();
    final messages = <Map<String, String>>[
      if (systemInstruction != null && systemInstruction.isNotEmpty)
        {'role': 'system', 'content': systemInstruction},
      {'role': 'user', 'content': prompt},
    ];

    final resp = await http
        .post(
          uri,
          headers: {
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ${apiKey.trim()}',
          },
          body: jsonEncode({
            'model': effectiveModel,
            'messages': messages,
            'temperature': temperature,
          }),
        )
        .timeout(timeout);

    final bodyText = utf8.decode(resp.bodyBytes, allowMalformed: true);
    if (resp.statusCode != 200) {
      throw StateError('大模型接口错误 (${resp.statusCode}): $bodyText');
    }

    final data = jsonDecode(bodyText) as Map<String, dynamic>;
    final choices = data['choices'] as List<dynamic>? ?? const [];
    if (choices.isEmpty) {
      throw StateError('大模型未返回候选内容');
    }
    final message = (choices.first as Map<String, dynamic>)['message']
        as Map<String, dynamic>?;
    final content = message?['content']?.toString() ?? '';
    if (content.trim().isEmpty) {
      throw StateError('大模型返回内容为空');
    }
    return content;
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
      timeout: const Duration(seconds: 35),
    );
    final start = raw.indexOf('{');
    final end = raw.lastIndexOf('}');
    if (start != -1 && end > start) {
      final obj =
          jsonDecode(raw.substring(start, end + 1)) as Map<String, dynamic>;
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
        feedback: obj['feedback']?.toString() ?? '已完成要点评估',
      );
    }
    throw StateError('大模型判分返回格式异常');
  }
}
