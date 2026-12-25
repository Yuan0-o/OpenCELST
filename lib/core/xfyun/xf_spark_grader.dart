import 'dart:async';
import 'dart:convert';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../auth/xf_key_pool.dart';
import 'xf_signer.dart';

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

String buildSparkLiteGradePayload({
  required String appId,
  required String rubricPrompt,
}) {
  return jsonEncode({
    'header': {'app_id': appId},
    'parameter': {
      'chat': {
        'domain': 'lite',
        'temperature': 0.1,
        'max_tokens': 512,
      },
    },
    'payload': {
      'message': {
        'text': [
          {'role': 'user', 'content': rubricPrompt},
        ],
      },
    },
  });
}

/// Grades open-ended CELST responses (Part B role play & Part C retelling) via Spark Lite WSS.
class XfSparkGrader {
  Future<SparkGradeResult> gradeOpenAnswer({
    required XfCredential cred,
    required String taskType,
    required String prompt,
    required String studentTranscript,
    required List<String> keyPoints,
    required double fullScore,
    String referenceAnswer = '',
  }) async {
    final rubric = '''
你是广东高考英语听说考试（CELST）阅卷老师。请严格按评分标准为考生转写回答打分，并只输出一个合法 JSON 对象（不要包含 Markdown 代码块或多余说明）。
题型: $taskType
题目要求: $prompt
满分: $fullScore
参考答案: $referenceAnswer
核心踩分点: ${jsonEncode(keyPoints)}
考生语音转写: ${studentTranscript.isEmpty ? "(空，未检测到作答)" : studentTranscript}

输出格式（严格 JSON）:
{"score": 1.5, "hit": ["命中的要点"], "missed": ["遗漏的要点"], "feedback": "一句简短中文语法与改进建议"}
''';

    final uri = buildXfSignedUri(
      host: 'spark-api.xf-yun.com',
      path: '/v1.1/chat',
      apiKey: cred.apiKey,
      apiSecret: cred.apiSecret,
    );
    final channel = WebSocketChannel.connect(uri);
    await channel.ready;

    final completer = Completer<String>();
    final buf = StringBuffer();

    final sub = channel.stream.listen(
      (event) {
        try {
          final json = jsonDecode(event.toString()) as Map<String, dynamic>;
          final header = json['header'] as Map<String, dynamic>? ?? const {};
          final code = (header['code'] as num?)?.toInt() ?? 0;
          if (code != 0) {
            if (!completer.isCompleted) {
              completer.completeError(
                XfApiException(code, header['message']?.toString() ?? 'Spark error', cred.name),
              );
            }
            return;
          }
          final payload = json['payload'] as Map<String, dynamic>?;
          final choices = payload?['choices'] as Map<String, dynamic>?;
          final textList = choices?['text'] as List<dynamic>? ?? const [];
          for (final t in textList) {
            buf.write((t as Map<String, dynamic>)['content']?.toString() ?? '');
          }
          final status = (header['status'] as num?)?.toInt() ?? 0;
          if (status == 2 && !completer.isCompleted) {
            completer.complete(buf.toString().trim());
          }
        } catch (e) {
          if (!completer.isCompleted) completer.completeError(e);
        }
      },
      onError: (Object e) {
        if (!completer.isCompleted) completer.completeError(e);
      },
      onDone: () {
        if (!completer.isCompleted) completer.complete(buf.toString().trim());
      },
    );

    try {
      channel.sink.add(buildSparkLiteGradePayload(
        appId: cred.appId,
        rubricPrompt: rubric,
      ));
      final raw = await completer.future.timeout(const Duration(seconds: 25));
      return _parseGradeJson(raw, fullScore: fullScore, keyPoints: keyPoints);
    } finally {
      await sub.cancel();
      await channel.sink.close(1000);
    }
  }

  SparkGradeResult _parseGradeJson(
    String raw, {
    required double fullScore,
    required List<String> keyPoints,
  }) {
    final start = raw.indexOf('{');
    final end = raw.lastIndexOf('}');
    if (start != -1 && end > start) {
      try {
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
          feedback: obj['feedback']?.toString() ?? '已按要点完成评估',
        );
      } catch (_) {}
    }
    return SparkGradeResult(
      score: 0,
      keyPointsHit: const [],
      keyPointsMissed: keyPoints,
      feedback: '模型返回格式异常：$raw',
    );
  }
}
