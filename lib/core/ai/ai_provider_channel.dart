import '../xfyun/xf_spark_grader.dart';

/// Capability channels reserved for multi-AI orchestration:
/// - [paperGeneration]: single-AI execution (one provider generates the full paper).
/// - [openGrading]: single-AI by default (Spark); supports multi-AI weighted grading.
/// - [assistant]: reserved channel for future in-app AI learning assistant.
enum AiCapability {
  paperGeneration,
  openGrading,
  assistant,
}

/// Extensible contract for pluggable LLM providers.
///
/// Today OpenCELST runs on the single iFlytek Spark (`spark-x2.6-4b`) pipeline;
/// future providers can implement this interface and register via
/// [AiProviderRegistry] without changing caller flows.
abstract class AiLlmProvider {
  const AiLlmProvider();

  String get id;
  String get displayName;
  bool get isConfigured;
  Set<AiCapability> get capabilities;
  double get gradingWeight => 1.0;

  Future<String> generateJsonText({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    Duration timeout = const Duration(seconds: 95),
  });

  Future<SparkGradeResult> gradeOpenAnswer({
    required String taskType,
    required String prompt,
    required String studentTranscript,
    required List<String> keyPoints,
    required double fullScore,
    String referenceAnswer = '',
  });

  Future<String> chatAssistant({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    Duration timeout = const Duration(seconds: 45),
  });
}

/// Default adapter wrapping [XfSparkGrader] (`spark-x2.6-4b`).
class SparkAiProvider extends AiLlmProvider {
  final XfSparkGrader grader;
  @override
  final Set<AiCapability> capabilities;
  @override
  final double gradingWeight;

  SparkAiProvider(
    this.grader, {
    this.capabilities = const {
      AiCapability.paperGeneration,
      AiCapability.openGrading,
      AiCapability.assistant,
    },
    this.gradingWeight = 1.0,
  });

  @override
  String get id => 'spark';

  @override
  String get displayName => '星火 (${grader.model})';

  @override
  bool get isConfigured => grader.isConfigured;

  @override
  Future<String> generateJsonText({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.6,
    Duration timeout = const Duration(seconds: 95),
  }) {
    return grader.generateJsonText(
      prompt: prompt,
      systemInstruction: systemInstruction,
      temperature: temperature,
      maxTokens: 8192,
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
  }) {
    return grader.gradeOpenAnswer(
      taskType: taskType,
      prompt: prompt,
      studentTranscript: studentTranscript,
      keyPoints: keyPoints,
      fullScore: fullScore,
      referenceAnswer: referenceAnswer,
    );
  }

  @override
  Future<String> chatAssistant({
    required String prompt,
    String? systemInstruction,
    double temperature = 0.7,
    Duration timeout = const Duration(seconds: 45),
  }) {
    return grader.chatAssistant(
      prompt: prompt,
      systemInstruction: systemInstruction,
      temperature: temperature,
      timeout: timeout,
    );
  }
}

/// Ordered registry routing each [AiCapability] to its eligible configured providers.
class AiProviderRegistry {
  final List<AiLlmProvider> providers;

  const AiProviderRegistry(this.providers);

  /// Returns the single primary configured provider for [capability]
  /// (used for single-AI paper generation and the reserved AI assistant).
  AiLlmProvider? primaryFor(AiCapability capability) {
    for (final provider in providers) {
      if (provider.isConfigured && provider.capabilities.contains(capability)) {
        return provider;
      }
    }
    return null;
  }

  /// Returns all configured providers supporting [capability]
  /// (used when multi-AI grading ensemble is enabled).
  List<AiLlmProvider> allFor(AiCapability capability) {
    return providers
        .where((p) => p.isConfigured && p.capabilities.contains(capability))
        .toList(growable: false);
  }
}
