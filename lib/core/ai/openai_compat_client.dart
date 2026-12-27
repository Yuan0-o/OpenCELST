import 'dart:convert';

import 'package:http/http.dart' as http;

import '../xfyun/xf_spark_grader.dart';
import 'ai_provider_channel.dart';

/// OpenAI-compatible REST client (DeepSeek, Zhipu GLM, SiliconFlow, Qwen, proxies, etc.)
/// implementing [AiLlmProvider] so future providers can plug into any capability channel.
class OpenAiCompatClient extends AiLlmProvider {
  static const String _envBaseUrl = String.fromEnvironment('LLM_BASE_URL');
  static const String _envApiKey = String.fromEnvironment('LLM_API_KEY');
  static const String _envModel = String.fromEnvironment('LLM_MODEL');

  static String get envBaseUrl => _envBaseUrl.trim();
  static String get envApiKey => _envApiKey.trim();
  static String get envModel => _envModel.trim();

  @override
  final String id;
  final String baseUrl;
  final String apiKey;
  final String model;
  final http.Client? httpClient;
  @override
  final Set<AiCapability> capabilities;
  @override
  final double gradingWeight;

  const OpenAiCompatClient({
    this.id = 'openai',
    required this.baseUrl,
    required this.apiKey,
    this.model = '',
    this.httpClient,
    this.capabilities = const {
      AiCapability.paperGeneration,
      AiCapability.openGrading,
      AiCapability.assistant,
    },
    this.gradingWeight = 1.0,
  });

  String get effectiveModel =>
      model.trim().isEmpty ? 'deepseek-chat' : model.trim();

  @override
  String get displayName => '$id ($effectiveModel)';

  @override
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

  @override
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

    final ownedClient = httpClient == null;
    final client = httpClient ?? http.Client();
    try {
      final resp = await client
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
    } finally {
      if (ownedClient) {
        client.close();
      }
    }
  }

  @override
  Future<String> chatAssistant({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    Duration timeout = const Duration(seconds: 45),
  }) {
    return generateJsonText(
      prompt: prompt,
      systemInstruction: systemInstruction,
      temperature: temperature,
      timeout: timeout,
    );
  }

  @override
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
    return parseSparkGradeJson(
      raw,
      fullScore: fullScore,
      keyPoints: keyPoints,
      throwOnInvalid: true,
    );
  }
}
