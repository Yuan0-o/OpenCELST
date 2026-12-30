import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'ai_provider_channel.dart';

/// Metadata for a pluggable underlying LLM option shown in Advanced Settings.
@immutable
class BaseModelInfo {
  final String id;
  final String name;
  final String subtitle;
  final String? badge;
  final bool isUnverified;
  final Set<AiCapability> capabilities;

  const BaseModelInfo({
    required this.id,
    required this.name,
    required this.subtitle,
    this.badge,
    this.isUnverified = false,
    this.capabilities = const {
      AiCapability.paperGeneration,
      AiCapability.openGrading,
      AiCapability.assistant,
    },
  });

  bool supports(AiCapability capability) => capabilities.contains(capability);

  factory BaseModelInfo.fromJson(Map<String, dynamic> json) {
    final id = (json['id'] ?? '').toString().trim().toLowerCase();
    final name = (json['name'] ?? id).toString().trim();
    final subtitle = (json['subtitle'] ?? '').toString().trim();
    final rawBadge = json['badge']?.toString().trim();
    final normalizedBadge =
        (rawBadge != null && rawBadge.isNotEmpty && rawBadge != '内置')
            ? rawBadge
            : null;
    final status = (json['status'] ?? '').toString().trim().toLowerCase();
    final caps = <AiCapability>{};
    final rawCaps = json['capabilities'];
    if (rawCaps is List) {
      for (final item in rawCaps) {
        final key = item.toString().trim().toLowerCase();
        switch (key) {
          case 'generation':
          case 'paper_generation':
            caps.add(AiCapability.paperGeneration);
            break;
          case 'grading':
          case 'open_grading':
            caps.add(AiCapability.openGrading);
            break;
          case 'assistant':
            caps.add(AiCapability.assistant);
            break;
        }
      }
    }
    return BaseModelInfo(
      id: id,
      name: name.isEmpty ? id : name,
      subtitle: subtitle,
      badge: normalizedBadge,
      isUnverified: status != 'ready',
      capabilities: caps.isEmpty
          ? const {
              AiCapability.paperGeneration,
              AiCapability.openGrading,
              AiCapability.assistant,
            }
          : Set<AiCapability>.unmodifiable(caps),
    );
  }
}

/// Registry of built-in and server-discovered underlying models.
class BaseModelCatalog {
  BaseModelCatalog._();

  static const String sparkId = 'spark';
  static const String customPrefix = 'custom:';

  static bool isCustomModelId(String id) =>
      id.trim().toLowerCase().startsWith(customPrefix);

  static String customModelId(String modelName) {
    final clean = modelName.trim();
    if (clean.isEmpty) return '';
    return isCustomModelId(clean)
        ? '$customPrefix${clean.substring(customPrefix.length).trim()}'
        : '$customPrefix$clean';
  }

  static String extractCustomModelName(String id) {
    final clean = id.trim();
    if (isCustomModelId(clean)) {
      return clean.substring(customPrefix.length).trim();
    }
    return clean;
  }

  /// Appends user-supplied custom API models with equal status across
  /// paper generation, open-ended grading, and assistant capabilities.
  static List<BaseModelInfo> mergeWithCustomModels(
    List<BaseModelInfo> base, {
    required bool customEnabled,
    required String protocol,
    required List<String> customModels,
  }) {
    if (!customEnabled || customModels.isEmpty) {
      return List<BaseModelInfo>.unmodifiable(base);
    }
    final result = List<BaseModelInfo>.from(base);
    final seen = result.map((m) => m.id).toSet();
    final protoLabel =
        protocol.trim().isEmpty ? 'OPENAI' : protocol.trim().toUpperCase();
    for (final raw in customModels) {
      final name = extractCustomModelName(raw);
      if (name.isEmpty) continue;
      final cid = customModelId(name);
      if (seen.add(cid)) {
        result.add(
          BaseModelInfo(
            id: cid,
            name: name,
            subtitle: '自定义模型 · $protoLabel',
            isUnverified: false,
            capabilities: const {
              AiCapability.paperGeneration,
              AiCapability.openGrading,
              AiCapability.assistant,
            },
          ),
        );
      }
    }
    return List<BaseModelInfo>.unmodifiable(result);
  }

  static const List<BaseModelInfo> builtinModels = [
    BaseModelInfo(
      id: sparkId,
      name: 'Spark-X2.6-4B',
      subtitle: '星辰 MaaS · spark-x2.6-4b',
      isUnverified: false,
    ),
  ];

  /// Merges built-in models with remote `/api/llm/models` entries, preserving
  /// built-in ordering while appending any future server-configured API models.
  static List<BaseModelInfo> mergeWithRemote(List<BaseModelInfo> remote) {
    final remoteById = <String, BaseModelInfo>{};
    for (final item in remote) {
      if (item.id.isNotEmpty) {
        remoteById[item.id] = item;
      }
    }
    final result = <BaseModelInfo>[];
    final seen = <String>{};
    for (final builtin in builtinModels) {
      final matched = remoteById[builtin.id];
      if (matched != null) {
        result.add(
          BaseModelInfo(
            id: builtin.id,
            name: matched.name.isNotEmpty ? matched.name : builtin.name,
            subtitle:
                matched.subtitle.isNotEmpty ? matched.subtitle : builtin.subtitle,
            badge: matched.badge ?? builtin.badge,
            isUnverified: matched.isUnverified,
            capabilities: matched.capabilities,
          ),
        );
      } else {
        result.add(builtin);
      }
      seen.add(builtin.id);
    }
    for (final item in remote) {
      final low = item.id.trim().toLowerCase();
      if (low == 'spark_lite' ||
          low == 'spark-lite' ||
          low == 'lite' ||
          low == 'sparklite') {
        continue;
      }
      if (item.id.isNotEmpty && seen.add(item.id)) {
        result.add(item);
      }
    }
    return List<BaseModelInfo>.unmodifiable(result);
  }

  /// Fetches available models from `GET <apiBaseUrl>/api/llm/models`, falling
  /// back silently to [builtinModels] when offline or unconfigured.
  static Future<List<BaseModelInfo>> fetchCatalog(
    String apiBaseUrl, {
    http.Client? client,
  }) async {
    var base = apiBaseUrl.trim();
    if (base.isEmpty) return builtinModels;
    while (base.endsWith('/')) {
      base = base.substring(0, base.length - 1);
    }
    final ownedClient = client == null;
    final activeClient = client ?? http.Client();
    try {
      final resp = await activeClient
          .get(
            Uri.parse('$base/api/llm/models'),
            headers: const {'Accept': 'application/json'},
          )
          .timeout(const Duration(seconds: 5));
      if (resp.statusCode != 200) return builtinModels;
      final decoded = jsonDecode(utf8.decode(resp.bodyBytes, allowMalformed: true));
      if (decoded is! Map) return builtinModels;
      final rawList = decoded['models'];
      if (rawList is! List) return builtinModels;
      final parsed = <BaseModelInfo>[];
      for (final item in rawList) {
        if (item is Map<String, dynamic>) {
          final info = BaseModelInfo.fromJson(item);
          if (info.id.isNotEmpty) parsed.add(info);
        } else if (item is Map) {
          final info = BaseModelInfo.fromJson(Map<String, dynamic>.from(item));
          if (info.id.isNotEmpty) parsed.add(info);
        }
      }
      return parsed.isEmpty ? builtinModels : mergeWithRemote(parsed);
    } catch (_) {
      return builtinModels;
    } finally {
      if (ownedClient) activeClient.close();
    }
  }

  static List<BaseModelInfo> forCapability(
    AiCapability capability, [
    List<BaseModelInfo> catalog = builtinModels,
  ]) {
    return catalog.where((m) => m.supports(capability)).toList(growable: false);
  }

  static BaseModelInfo? findById(
    String id, [
    List<BaseModelInfo> catalog = builtinModels,
  ]) {
    final raw = id.trim();
    if (isCustomModelId(raw)) {
      final target = customModelId(raw);
      for (final m in catalog) {
        if (m.id == target) return m;
      }
      final name = extractCustomModelName(raw);
      if (name.isNotEmpty) {
        return BaseModelInfo(
          id: target,
          name: name,
          subtitle: '自定义模型',
          isUnverified: false,
        );
      }
      return null;
    }
    final norm = raw.toLowerCase();
    for (final m in catalog) {
      if (m.id == norm) return m;
    }
    for (final m in builtinModels) {
      if (m.id == norm) return m;
    }
    return null;
  }

  static String displayNameFor(
    String id, [
    List<BaseModelInfo> catalog = builtinModels,
  ]) {
    if (isCustomModelId(id)) {
      return extractCustomModelName(id);
    }
    final found = findById(id, catalog);
    return found != null ? found.name : id;
  }
}

/// Persisted underlying model configuration for paper generation (single-select),
/// open-ended grading (multi-select with percentage weights summing to 100), and
/// AI assistant (single-select).
@immutable
class BaseModelSettings {
  static const String _prefsKey = 'opencelst_base_model_settings_v1';

  /// Emits whenever base model settings are saved or reset from any screen.
  static final ValueNotifier<int> changes = ValueNotifier<int>(0);

  final String paperModelId;
  final Map<String, int> gradingWeights;
  final String assistantModelId;
  final List<String> selectedCustomModels;
  final String activeAssistantModel;

  const BaseModelSettings({
    this.paperModelId = BaseModelCatalog.sparkId,
    this.gradingWeights = const {BaseModelCatalog.sparkId: 100},
    this.assistantModelId = BaseModelCatalog.sparkId,
    this.selectedCustomModels = const [],
    this.activeAssistantModel = '',
  });

  bool get isDefault =>
      paperModelId == BaseModelCatalog.sparkId &&
      assistantModelId == BaseModelCatalog.sparkId &&
      gradingWeights.length == 1 &&
      gradingWeights[BaseModelCatalog.sparkId] == 100 &&
      selectedCustomModels.isEmpty &&
      activeAssistantModel.isEmpty;

  bool isGradingModelSelected(String id) =>
      gradingWeights.containsKey(_normId(id));

  int gradingPercentFor(String id) => gradingWeights[_normId(id)] ?? 0;

  /// Fractional weights (summing to ~1.0) suitable for `/api/grade-open`.
  Map<String, double> get normalizedGradingWeights {
    final out = <String, double>{};
    for (final entry in gradingWeights.entries) {
      out[entry.key] = (entry.value / 100.0 * 10000).round() / 10000.0;
    }
    return Map<String, double>.unmodifiable(out);
  }

  Map<String, dynamic> toJson() => {
        'paper_model_id': paperModelId,
        'grading_weights': Map<String, int>.from(gradingWeights),
        'assistant_model_id': assistantModelId,
        'selected_custom_models': List<String>.from(selectedCustomModels),
        'active_assistant_model': activeAssistantModel,
      };

  factory BaseModelSettings.fromJson(Map<String, dynamic> json) {
    final paperRaw = (json['paper_model_id'] ?? '').toString();
    final assistantRaw = (json['assistant_model_id'] ?? '').toString();
    String migrateLite(String id) {
      final low = id.toLowerCase();
      if (low == 'spark_lite' || low == 'spark-lite' || low == 'lite' || low == 'sparklite') {
        return BaseModelCatalog.sparkId;
      }
      return id;
    }
    final paperId = migrateLite(_normId(paperRaw));
    final assistantId = migrateLite(_normId(assistantRaw));
    final rawWeights = json['grading_weights'];
    final parsedWeights = <String, num>{};
    if (rawWeights is Map) {
      for (final entry in rawWeights.entries) {
        final key = migrateLite(_normId(entry.key.toString()));
        final val = entry.value;
        if (key.isEmpty) continue;
        if (val is num && val.isFinite && val > 0) {
          parsedWeights[key] = (parsedWeights[key] ?? 0) + val;
        }
      }
    }
    final rawSelected = json['selected_custom_models'];
    final selectedList = <String>[];
    if (rawSelected is List) {
      for (final item in rawSelected) {
        final s = item.toString().trim();
        if (s.isNotEmpty && !selectedList.contains(s)) {
          selectedList.add(s);
        }
      }
    }
    final activeAssist = (json['active_assistant_model'] ?? '').toString().trim();
    return BaseModelSettings(
      paperModelId: paperId.isEmpty ? BaseModelCatalog.sparkId : paperId,
      gradingWeights: _sanitizeWeights(parsedWeights),
      assistantModelId:
          assistantId.isEmpty ? BaseModelCatalog.sparkId : assistantId,
      selectedCustomModels: List<String>.unmodifiable(selectedList),
      activeAssistantModel: activeAssist,
    );
  }

  static Future<BaseModelSettings> load() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_prefsKey);
      if (raw == null || raw.isEmpty) return const BaseModelSettings();
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) {
        return BaseModelSettings.fromJson(decoded);
      }
      if (decoded is Map) {
        return BaseModelSettings.fromJson(Map<String, dynamic>.from(decoded));
      }
      return const BaseModelSettings();
    } catch (_) {
      return const BaseModelSettings();
    }
  }

  Future<void> save() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_prefsKey, jsonEncode(toJson()));
    } catch (_) {
    } finally {
      changes.value++;
    }
  }

  static Future<BaseModelSettings> reset() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_prefsKey);
    } catch (_) {
    } finally {
      changes.value++;
    }
    return const BaseModelSettings();
  }

  BaseModelSettings selectPaperModel(String id) {
    final norm = _normId(id);
    if (norm.isEmpty || norm == paperModelId) return this;
    return BaseModelSettings(
      paperModelId: norm,
      gradingWeights: gradingWeights,
      assistantModelId: assistantModelId,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  BaseModelSettings selectAssistantModel(String id) {
    final norm = _normId(id);
    if (norm.isEmpty || norm == assistantModelId) return this;
    return BaseModelSettings(
      paperModelId: paperModelId,
      gradingWeights: gradingWeights,
      assistantModelId: norm,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  BaseModelSettings setSelectedCustomModels(List<String> models) {
    final cleaned = <String>[];
    for (final raw in models) {
      final s = raw.trim();
      if (s.isNotEmpty && !cleaned.contains(s)) cleaned.add(s);
    }
    return BaseModelSettings(
      paperModelId: paperModelId,
      gradingWeights: gradingWeights,
      assistantModelId: assistantModelId,
      selectedCustomModels: List<String>.unmodifiable(cleaned),
      activeAssistantModel: activeAssistantModel,
    );
  }

  /// Toggles a grading model ON/OFF while guaranteeing at least one model stays
  /// selected and all active percentages are >= 1 and sum strictly to 100.
  BaseModelSettings toggleGradingModel(String id) {
    final norm = _normId(id);
    if (norm.isEmpty) return this;

    final next = Map<String, int>.from(gradingWeights);
    if (next.containsKey(norm)) {
      if (next.length <= 1) return this;
      next.remove(norm);
      final redistributed = _distributeTotal(next, 100);
      return BaseModelSettings(
        paperModelId: paperModelId,
        gradingWeights: Map<String, int>.unmodifiable(redistributed),
        assistantModelId: assistantModelId,
        selectedCustomModels: selectedCustomModels,
        activeAssistantModel: activeAssistantModel,
      );
    }

    final newCount = next.length + 1;
    final newShare = (100 / newCount).round().clamp(1, 100 - next.length);
    final scaled = _distributeTotal(next, 100 - newShare);
    scaled[norm] = newShare;
    return BaseModelSettings(
      paperModelId: paperModelId,
      gradingWeights: Map<String, int>.unmodifiable(scaled),
      assistantModelId: assistantModelId,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  /// Sets [id]'s grading percentage and proportionally rebalances the remaining
  /// selected models so the total stays strictly 100% (each >= 1%).
  BaseModelSettings setGradingWeight(String id, int targetPercent) {
    final norm = _normId(id);
    if (!gradingWeights.containsKey(norm) || gradingWeights.length <= 1) {
      return this;
    }
    final others = <String, int>{};
    for (final entry in gradingWeights.entries) {
      if (entry.key != norm) others[entry.key] = entry.value;
    }
    final maxAllowed = 100 - others.length;
    final target = targetPercent.clamp(1, maxAllowed);
    final rebalanced = _distributeTotal(others, 100 - target);

    final out = <String, int>{};
    for (final key in gradingWeights.keys) {
      out[key] = key == norm ? target : (rebalanced[key] ?? 1);
    }
    return BaseModelSettings(
      paperModelId: paperModelId,
      gradingWeights: Map<String, int>.unmodifiable(out),
      assistantModelId: assistantModelId,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  /// Splits 100% evenly across all currently selected grading models.
  BaseModelSettings equalizeGradingWeights() {
    final keys = gradingWeights.keys.toList(growable: false);
    if (keys.isEmpty) {
      return BaseModelSettings(
        paperModelId: paperModelId,
        gradingWeights: const {BaseModelCatalog.sparkId: 100},
        assistantModelId: assistantModelId,
        selectedCustomModels: selectedCustomModels,
        activeAssistantModel: activeAssistantModel,
      );
    }
    final base = 100 ~/ keys.length;
    final remainder = 100 % keys.length;
    final out = <String, int>{};
    for (var i = 0; i < keys.length; i++) {
      out[keys[i]] = base + (i < remainder ? 1 : 0);
    }
    return BaseModelSettings(
      paperModelId: paperModelId,
      gradingWeights: Map<String, int>.unmodifiable(out),
      assistantModelId: assistantModelId,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  /// Removes any `custom:*` selections that are no longer in [validCustomIds],
  /// falling back to built-in [BaseModelCatalog.sparkId] and rebalancing weights.
  BaseModelSettings pruneUnavailableCustomModels(Set<String> validCustomIds) {
    final nextPaper = BaseModelCatalog.isCustomModelId(paperModelId) &&
            !validCustomIds.contains(paperModelId)
        ? BaseModelCatalog.sparkId
        : paperModelId;
    final nextAssistant = BaseModelCatalog.isCustomModelId(assistantModelId) &&
            !validCustomIds.contains(assistantModelId)
        ? BaseModelCatalog.sparkId
        : assistantModelId;
    final keptWeights = <String, int>{};
    for (final entry in gradingWeights.entries) {
      if (BaseModelCatalog.isCustomModelId(entry.key) &&
          !validCustomIds.contains(entry.key)) {
        continue;
      }
      keptWeights[entry.key] = entry.value;
    }
    final nextWeights = keptWeights.isEmpty
        ? const {BaseModelCatalog.sparkId: 100}
        : _sanitizeWeights(keptWeights);
    if (nextPaper == paperModelId &&
        nextAssistant == assistantModelId &&
        mapEquals(nextWeights, gradingWeights)) {
      return this;
    }
    return BaseModelSettings(
      paperModelId: nextPaper,
      gradingWeights: nextWeights,
      assistantModelId: nextAssistant,
      selectedCustomModels: selectedCustomModels,
      activeAssistantModel: activeAssistantModel,
    );
  }

  static String _normId(String raw) {
    final trimmed = raw.trim();
    if (BaseModelCatalog.isCustomModelId(trimmed)) {
      return BaseModelCatalog.customModelId(trimmed);
    }
    return trimmed.toLowerCase();
  }

  static Map<String, int> _sanitizeWeights(Map<String, num> raw) {
    if (raw.isEmpty) {
      return const {BaseModelCatalog.sparkId: 100};
    }
    final asInt = <String, double>{};
    for (final entry in raw.entries) {
      if (entry.key.isNotEmpty && entry.value > 0 && entry.value.isFinite) {
        asInt[entry.key] = entry.value.toDouble();
      }
    }
    if (asInt.isEmpty) {
      return const {BaseModelCatalog.sparkId: 100};
    }
    if (asInt.length == 1) {
      return Map<String, int>.unmodifiable({asInt.keys.first: 100});
    }
    final distributed = _distributeDoubleTotal(asInt, 100);
    return Map<String, int>.unmodifiable(distributed);
  }

  static Map<String, int> _distributeTotal(Map<String, int> weights, int total) {
    final asDouble = <String, double>{
      for (final e in weights.entries) e.key: e.value.toDouble(),
    };
    return _distributeDoubleTotal(asDouble, total);
  }

  /// Largest-remainder proportional integer allocation guaranteeing every key
  /// receives at least 1 and the sum equals [total].
  static Map<String, int> _distributeDoubleTotal(
    Map<String, double> weights,
    int total,
  ) {
    if (weights.isEmpty) return <String, int>{};
    final keys = weights.keys.toList(growable: false);
    if (keys.length == 1) {
      return <String, int>{keys.first: total};
    }
    final effectiveTotal = math.max(total, keys.length);
    final rawSum = weights.values.fold<double>(0.0, (a, b) => a + math.max(0.0, b));
    final fallbackSum = keys.length.toDouble();
    final denom = rawSum > 0 ? rawSum : fallbackSum;

    // Reserve 1 per key so no selected model ever collapses to 0%.
    final pool = effectiveTotal - keys.length;
    final floors = <String, int>{};
    final remainders = <MapEntry<String, double>>[];
    var assigned = 0;

    for (final k in keys) {
      final w = rawSum > 0 ? math.max(0.0, weights[k] ?? 0.0) : 1.0;
      final exact = (w / denom) * pool;
      final base = exact.floor();
      floors[k] = 1 + base;
      assigned += 1 + base;
      remainders.add(MapEntry(k, exact - base));
    }

    final diff = effectiveTotal - assigned;
    if (diff > 0) {
      remainders.sort((a, b) => b.value.compareTo(a.value));
      for (var i = 0; i < diff; i++) {
        final key = remainders[i % remainders.length].key;
        floors[key] = (floors[key] ?? 1) + 1;
      }
    }

    return floors;
  }
}
