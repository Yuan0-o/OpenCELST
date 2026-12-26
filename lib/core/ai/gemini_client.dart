import 'dart:convert';

import 'package:http/http.dart' as http;

import '../xfyun/xf_spark_grader.dart';

/// Google Gemini REST client for JSON paper generation and open-ended CELST grading.
class GeminiClient {
  static const String defaultModel = 'gemini-2.5-flash';
  static const String _envApiKey = String.fromEnvironment('GEMINI_API_KEY');

  final String apiKey;
  final String model;

  const GeminiClient({
    required this.apiKey,
    this.model = defaultModel,
  });

  static String get envApiKey => _envApiKey.trim();

  bool get isConfigured => apiKey.trim().isNotEmpty;

  Future<String> generateJsonText({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.6,
    Duration timeout = const Duration(seconds: 90),
  }) async {
    final uri = Uri.parse(
      'https://generativelanguage.googleapis.com/v1beta/models/$model:generateContent?key=${Uri.encodeQueryComponent(apiKey.trim())}',
    );
    final body = <String, dynamic>{
      if (systemInstruction != null && systemInstruction.isNotEmpty)
        'system_instruction': {
          'parts': [
            {'text': systemInstruction},
          ],
        },
      'contents': [
        {
          'role': 'user',
          'parts': [
            {'text': prompt},
          ],
        },
      ],
      'generationConfig': {
        'temperature': temperature,
        'responseMimeType': 'application/json',
      },
    };

    final resp = await http
        .post(
          uri,
          headers: const {'Content-Type': 'application/json'},
          body: jsonEncode(body),
        )
        .timeout(timeout);

    if (resp.statusCode != 200) {
      throw StateError('Gemini API 错误 (${resp.statusCode}): ${resp.body}');
    }
    final data = jsonDecode(utf8.decode(resp.bodyBytes)) as Map<String, dynamic>;
    final candidates = data['candidates'] as List<dynamic>? ?? const [];
    if (candidates.isEmpty) {
      throw StateError('Gemini 未返回候选内容');
    }
    final content = (candidates.first as Map<String, dynamic>)['content']
        as Map<String, dynamic>?;
    final parts = content?['parts'] as List<dynamic>? ?? const [];
    if (parts.isEmpty) {
      throw StateError('Gemini 返回内容为空');
    }
    return (parts.first as Map<String, dynamic>)['text']?.toString() ?? '';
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
      timeout: const Duration(seconds: 30),
    );
    final start = raw.indexOf('{');
    final end = raw.lastIndexOf('}');
    if (start != -1 && end > start) {
      final obj = jsonDecode(raw.substring(start, end + 1)) as Map<String, dynamic>;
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
    throw StateError('Gemini 判分返回格式异常');
  }
}
