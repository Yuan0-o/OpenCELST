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

/// Builds a unified CELST rubric prompt for open-ended grading across
/// Spark Lite, Gemini, and OpenAI-compatible models.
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
评分细则（Part B 角色扮演-三问，满分 $fullScore）：
- 语义准确表达中文提问意图且语法基本正确，即给满分 $fullScore；
- 有轻微语法瑕疵但不影响理解，给 1.5；
- 仅表达部分信息或语法错误明显但勉强可懂，给 0.5~1.0；
- 答非所问、未作答或完全无法理解，给 0.0；
- 参考答案中以 " / " 分隔的多个句子为等价问法，命中任一或语义等价即可；
- 下方「参考关键词」仅是多个等价表达的词池，绝不要求全部命中；
- 考生转写来自语音识别（ASR），请容忍标点缺失、大小写、数字/英文拼写差异（如 2 与 two）及轻微同音误差。''';
  } else if (taskType.contains('回答')) {
    taskRule = '''
评分细则（Part B 角色扮演-五答，满分 $fullScore）：
- 准确答出问题所需的核心信息即给满分 $fullScore；简短回答（如 "For two years." / "A friend."）同样满分，不要求完整长句；
- 信息基本正确但有轻微语法或表达瑕疵，给 1.5；
- 仅答出部分关键信息，给 0.5~1.0；
- 答非所问、未作答或核心信息错误，给 0.0；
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
