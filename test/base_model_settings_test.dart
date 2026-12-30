import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_provider_channel.dart';
import 'package:opencelst/core/ai/assistant_service.dart';
import 'package:opencelst/core/ai/base_model_settings.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  group('BaseModelSettings state & persistence', () {
    test('defaults use Spark-X2.6-4B across all three channels', () {
      const s = BaseModelSettings();
      expect(s.isDefault, isTrue);
      expect(s.paperModelId, BaseModelCatalog.sparkId);
      expect(s.assistantModelId, BaseModelCatalog.sparkId);
      expect(s.gradingWeights, {BaseModelCatalog.sparkId: 100});
      expect(s.normalizedGradingWeights, {BaseModelCatalog.sparkId: 1.0});
      expect(
        BaseModelCatalog.builtinModels.map((m) => m.id).toList(),
        [BaseModelCatalog.sparkId],
      );
      expect(BaseModelCatalog.builtinModels.first.badge, isNull);
    });

    test('fromJson preserves spark and custom models cleanly', () async {
      final parsed = BaseModelSettings.fromJson({
        'paper_model_id': 'spark',
        'assistant_model_id': 'spark',
        'grading_weights': {'spark': 60, 'deepseek': 40},
        'selected_custom_models': ['gpt-4o-mini'],
        'active_assistant_model': 'gpt-4o-mini',
      });
      expect(parsed.paperModelId, BaseModelCatalog.sparkId);
      expect(parsed.assistantModelId, BaseModelCatalog.sparkId);
      expect(parsed.gradingWeights, {
        BaseModelCatalog.sparkId: 60,
        'deepseek': 40,
      });
      expect(parsed.selectedCustomModels, ['gpt-4o-mini']);
      expect(parsed.activeAssistantModel, 'gpt-4o-mini');

      SharedPreferences.setMockInitialValues({
        'opencelst_base_model_settings_v1': jsonEncode({
          'paper_model_id': 'spark',
          'assistant_model_id': 'spark',
          'grading_weights': {'spark': 100},
          'selected_custom_models': ['gpt-4o-mini'],
          'active_assistant_model': 'gpt-4o-mini',
        }),
      });
      final loaded = await BaseModelSettings.load();
      expect(loaded.paperModelId, BaseModelCatalog.sparkId);
      expect(loaded.assistantModelId, BaseModelCatalog.sparkId);
      expect(loaded.gradingWeights, {BaseModelCatalog.sparkId: 100});
      expect(loaded.selectedCustomModels, ['gpt-4o-mini']);
      expect(loaded.activeAssistantModel, 'gpt-4o-mini');
    });

    test('paper and assistant single-select are independent', () {
      const s = BaseModelSettings();
      final next = s.selectPaperModel('deepseek');
      expect(next.paperModelId, 'deepseek');
      expect(next.assistantModelId, BaseModelCatalog.sparkId);

      final next2 = next.selectAssistantModel('qwen');
      expect(next2.paperModelId, 'deepseek');
      expect(next2.assistantModelId, 'qwen');
    });

    test('multi-select grading toggles, guards last model, rebalances & preserves custom models', () {
      var s = const BaseModelSettings(
        selectedCustomModels: ['gpt-4o-mini', 'claude-sonnet'],
        activeAssistantModel: 'gpt-4o-mini',
      );
      // Cannot deselect the only remaining model.
      s = s.toggleGradingModel(BaseModelCatalog.sparkId);
      expect(s.gradingWeights, {BaseModelCatalog.sparkId: 100});

      // Enable second model -> 50 / 50.
      s = s.toggleGradingModel('deepseek');
      expect(s.gradingWeights, {
        BaseModelCatalog.sparkId: 50,
        'deepseek': 50,
      });

      // Drag slider to 70% -> companion becomes 30%.
      s = s.setGradingWeight(BaseModelCatalog.sparkId, 70);
      expect(s.gradingWeights, {
        BaseModelCatalog.sparkId: 70,
        'deepseek': 30,
      });

      // Add a third API model -> total always 100 and all >= 1.
      s = s.toggleGradingModel('qwen');
      expect(s.gradingWeights.length, 3);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
      expect(s.gradingWeights.values.every((w) => w >= 1), isTrue);

      // Rebalance with 3 models -> total stays 100.
      s = s.setGradingWeight('qwen', 50);
      expect(s.gradingPercentFor('qwen'), 50);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);

      // Equalize splits 100 into 34 / 33 / 33 AND preserves custom assistant models.
      s = s.equalizeGradingWeights();
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
      expect(s.gradingWeights.values.every((w) => w == 33 || w == 34), isTrue);
      expect(s.selectedCustomModels, ['gpt-4o-mini', 'claude-sonnet']);
      expect(s.activeAssistantModel, 'gpt-4o-mini');

      // Remove deepseek -> redistributes back to 100.
      s = s.toggleGradingModel('deepseek');
      expect(s.isGradingModelSelected('deepseek'), isFalse);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
    });

    test('save / load / reset round trip', () async {
      final initial = const BaseModelSettings(
        selectedCustomModels: ['gpt-4o-mini'],
        activeAssistantModel: 'gpt-4o-mini',
      )
          .selectPaperModel('deepseek')
          .toggleGradingModel('deepseek')
          .setGradingWeight(BaseModelCatalog.sparkId, 65)
          .selectAssistantModel('qwen');
      await initial.save();

      final loaded = await BaseModelSettings.load();
      expect(loaded.paperModelId, 'deepseek');
      expect(loaded.assistantModelId, 'qwen');
      expect(loaded.gradingWeights, {
        BaseModelCatalog.sparkId: 65,
        'deepseek': 35,
      });
      expect(loaded.selectedCustomModels, ['gpt-4o-mini']);
      expect(loaded.activeAssistantModel, 'gpt-4o-mini');

      final reset = await BaseModelSettings.reset();
      expect(reset.isDefault, isTrue);
      final afterReset = await BaseModelSettings.load();
      expect(afterReset.isDefault, isTrue);
    });

    test('BaseModelCatalog.mergeWithRemote merges built-in Spark and future API models', () {
      final merged = BaseModelCatalog.mergeWithRemote([
        BaseModelInfo.fromJson({
          'id': 'spark',
          'name': 'Spark-X2.6-4B',
          'subtitle': '星辰 MaaS · spark-x2.6-4b',
          'badge': '内置',
          'status': 'ready',
        }),
        const BaseModelInfo(
          id: 'deepseek',
          name: 'deepseek (deepseek-chat)',
          subtitle: '扩展 API · deepseek-chat',
          badge: '扩展',
          isUnverified: false,
          capabilities: {AiCapability.openGrading, AiCapability.assistant},
        ),
      ]);
      expect(merged.map((m) => m.id).toList(), [
        BaseModelCatalog.sparkId,
        'deepseek',
      ]);
      expect(merged.first.badge, isNull);
      expect(merged.last.badge, '扩展');
      expect(
        BaseModelCatalog.forCapability(AiCapability.paperGeneration, merged)
            .map((m) => m.id)
            .toList(),
        [BaseModelCatalog.sparkId],
      );
      expect(
        BaseModelCatalog.forCapability(AiCapability.openGrading, merged)
            .map((m) => m.id)
            .toList(),
        [BaseModelCatalog.sparkId, 'deepseek'],
      );
    });
  });

  group('Service wiring', () {
    test('AssistantService sends selected modelId in request body', () async {
      Map<String, dynamic>? sent;
      final client = MockClient.streaming((req, body) async {
        sent = jsonDecode(await body.bytesToString()) as Map<String, dynamic>;
        return http.StreamedResponse(
          Stream.value(utf8.encode('data: ${jsonEncode({"done": true})}\n\n')),
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      final svc = AssistantService(auth, clientFactory: () => client);
      await svc
          .streamChat(
            history: [
              AssistantMessage(
                id: 'u1',
                role: 'user',
                content: 'hi',
                createdAt: DateTime(2026),
              ),
            ],
            context: '',
            modelId: BaseModelCatalog.sparkId,
          )
          .toList();
      expect(sent?['model'], BaseModelCatalog.sparkId);
    });

    test('CelstEvaluator sends persisted grading_weights to /api/grade-open', () async {
      final cfg = const BaseModelSettings()
          .toggleGradingModel('deepseek')
          .setGradingWeight(BaseModelCatalog.sparkId, 60);
      await cfg.save();

      Map<String, dynamic>? sent;
      final client = MockClient((req) async {
        sent = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({
            'score': 18.0,
            'hit': ['k1'],
            'missed': [],
            'feedback': 'ok',
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final evaluator = CelstEvaluator(
        XfKeyPool(),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv',
        httpClient: client,
      );
      final res = await evaluator.gradeOpenTranscript(
        taskType: '故事复述',
        prompt: 'hint',
        studentTranscript: 'Tom went home.',
        keyPoints: const ['k1'],
        fullScore: 24.0,
      );
      expect(res.score, 18.0);
      expect(sent?['grading_weights'], {
        BaseModelCatalog.sparkId: 0.6,
        'deepseek': 0.4,
      });
    });
  });

  testWidgets('AdvancedSettingsPage renders 底层模型 subsections without Spark Lite',
      (tester) async {
    tester.view.physicalSize = const Size(390, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const AdvancedSettingsPage(),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('底层模型'), findsOneWidget);
    expect(find.text('生卷模型 · 单选'), findsOneWidget);
    expect(find.text('评分模型（开放题评分） · 可多选'), findsOneWidget);
    expect(find.text('助手底层模型 · 单选'), findsOneWidget);
    expect(find.text('自定义大模型接口'), findsOneWidget);
    expect(find.textContaining('AURE'), findsNothing);
    expect(find.textContaining('为生卷、开放题评分'), findsNothing);
    expect(find.textContaining('AI 生成模拟卷与板块特训'), findsNothing);
    expect(find.textContaining('用于 Part B'), findsNothing);
    expect(find.textContaining('Aure 对话时使用'), findsNothing);
    expect(find.textContaining('已开启下方自定义 API'), findsNothing);
    expect(find.text('Spark-X2.6-4B'), findsNWidgets(4));
    expect(find.textContaining('内置'), findsNothing);
    expect(find.text('Spark Lite'), findsNothing);
    expect(find.text('接口规范说明'), findsNothing);
  });

  test('mergeWithCustomModels grants equal capabilities across all 3 channels',
      () {
    final merged = BaseModelCatalog.mergeWithCustomModels(
      BaseModelCatalog.builtinModels,
      customEnabled: true,
      protocol: 'openai',
      customModels: const ['gpt-4o', 'claude-3-7', 'gemini-2.5'],
    );
    expect(merged.length, 4);
    for (final cap in const [
      AiCapability.paperGeneration,
      AiCapability.openGrading,
      AiCapability.assistant,
    ]) {
      final list = BaseModelCatalog.forCapability(cap, merged);
      expect(list.length, 4);
      expect(
        list.map((m) => m.id).toList(),
        [
          BaseModelCatalog.sparkId,
          'custom:gpt-4o',
          'custom:claude-3-7',
          'custom:gemini-2.5',
        ],
      );
    }

    final selected = const BaseModelSettings()
        .selectPaperModel('custom:gpt-4o')
        .selectAssistantModel('custom:claude-3-7')
        .toggleGradingModel('custom:gemini-2.5');
    final pruned = selected.pruneUnavailableCustomModels(const {'custom:gpt-4o'});
    expect(pruned.paperModelId, 'custom:gpt-4o');
    expect(pruned.assistantModelId, BaseModelCatalog.sparkId);
    expect(pruned.gradingWeights.keys, [BaseModelCatalog.sparkId]);
  });

  testWidgets(
      'AdvancedSettingsPage shows compact searchable picker dialogs when >3 models exist',
      (tester) async {
    tester.view.physicalSize = const Size(390, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await const AssistantCustomLlm(
      enabled: true,
      protocol: 'openai',
      baseUrl: 'https://api.example.com/v1',
      apiKey: 'sk-test-123456',
      model: 'gpt-4o',
    ).save();
    await const BaseModelSettings()
        .setSelectedCustomModels(const ['gpt-4o', 'claude-3-7', 'gemini-2.5'])
        .save();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const AdvancedSettingsPage(),
      ),
    );
    await tester.pumpAndSettle();

    // All 3 model sections (paper, grading, assistant) collapse into pickers.
    expect(find.byIcon(Icons.unfold_more_rounded), findsNWidgets(3));
    expect(find.text('选择评分模型'), findsOneWidget);
    expect(find.text('自定义大模型接口'), findsOneWidget);
    expect(find.text('Aure 自定义大模型接口'), findsNothing);

    await tester.ensureVisible(find.text('选择评分模型'));
    await tester.tap(find.text('选择评分模型'));
    await tester.pumpAndSettle();

    final dlg = find.byType(AlertDialog);
    expect(dlg, findsOneWidget);
    expect(
      find.descendant(of: dlg, matching: find.text('搜索模型名称')),
      findsOneWidget,
    );
    expect(
      find.descendant(of: dlg, matching: find.text('gpt-4o')),
      findsOneWidget,
    );
    expect(
      find.descendant(of: dlg, matching: find.text('claude-3-7')),
      findsOneWidget,
    );
    expect(
      find.descendant(of: dlg, matching: find.text('gemini-2.5')),
      findsOneWidget,
    );
  });

  testWidgets(
      'AdvancedSettingsPage custom API section is collapsible and starts collapsed when configured',
      (tester) async {
    tester.view.physicalSize = const Size(390, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await const AssistantCustomLlm(
      enabled: true,
      protocol: 'openai',
      baseUrl: 'https://api.example.com/v1',
      apiKey: 'sk-test-123456',
      model: 'gpt-4o',
    ).save();
    await const BaseModelSettings()
        .setSelectedCustomModels(const ['gpt-4o'])
        .save();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const AdvancedSettingsPage(),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('展开配置'), findsOneWidget);
    expect(find.byKey(AdvancedSettingsPage.customApiFetchButtonKey), findsNothing);

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiExpandToggleKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiExpandToggleKey));
    await tester.pumpAndSettle();

    expect(find.text('收起配置'), findsOneWidget);
    expect(
      find.byKey(AdvancedSettingsPage.customApiFetchButtonKey),
      findsOneWidget,
    );

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiExpandToggleKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiExpandToggleKey));
    await tester.pumpAndSettle();

    expect(find.text('展开配置'), findsOneWidget);
    expect(find.byKey(AdvancedSettingsPage.customApiFetchButtonKey), findsNothing);

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiSwitchKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiSwitchKey));
    await tester.pumpAndSettle();

    expect(find.text('展开配置'), findsNothing);
    expect(find.text('收起配置'), findsNothing);

    await tester.tap(find.byKey(AdvancedSettingsPage.customApiSwitchKey));
    await tester.pumpAndSettle();

    expect(find.text('收起配置'), findsOneWidget);
    expect(
      find.byKey(AdvancedSettingsPage.customApiFetchButtonKey),
      findsOneWidget,
    );
  });

  testWidgets(
      'AdvancedSettingsPage shows fetched custom models dialog before adding selected models to model list',
      (tester) async {
    tester.view.physicalSize = const Size(390, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await const AssistantCustomLlm(
      enabled: true,
      protocol: 'openai',
      baseUrl: 'https://api.example.com/v1',
      apiKey: 'sk-test-123456',
      model: '',
    ).save();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: AdvancedSettingsPage(
          fetchCustomModelsOverride: ({
            required String baseUrl,
            required String apiKey,
            required String protocol,
          }) async =>
              const ['gpt-4o', 'claude-3-7', 'gemini-2.5', 'o3-mini'],
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiExpandToggleKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiExpandToggleKey));
    await tester.pumpAndSettle();

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiFetchButtonKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiFetchButtonKey));
    await tester.pumpAndSettle();

    var dlg = find.byType(AlertDialog);
    expect(dlg, findsOneWidget);
    expect(
      find.descendant(of: dlg, matching: find.text('选择要添加的模型')),
      findsOneWidget,
    );
    for (final m in const ['gpt-4o', 'claude-3-7', 'gemini-2.5', 'o3-mini']) {
      expect(find.descendant(of: dlg, matching: find.text(m)), findsOneWidget);
    }

    await tester.tap(find.descendant(of: dlg, matching: find.text('取消')));
    await tester.pumpAndSettle();

    expect(find.byType(AlertDialog), findsNothing);
    expect(
      find.byKey(AdvancedSettingsPage.paperModelRowKey('custom:gpt-4o')),
      findsNothing,
    );
    expect((await BaseModelSettings.load()).selectedCustomModels, isEmpty);

    await tester.ensureVisible(
      find.byKey(AdvancedSettingsPage.customApiRepickButtonKey),
    );
    await tester.tap(find.byKey(AdvancedSettingsPage.customApiRepickButtonKey));
    await tester.pumpAndSettle();

    dlg = find.byType(AlertDialog);
    expect(dlg, findsOneWidget);
    await tester.tap(find.descendant(of: dlg, matching: find.text('gpt-4o')));
    await tester.pumpAndSettle();
    await tester
        .tap(find.descendant(of: dlg, matching: find.text('gemini-2.5')));
    await tester.pumpAndSettle();
    await tester.tap(find.descendant(of: dlg, matching: find.text('确定 (2)')));
    await tester.pumpAndSettle();

    expect(
      find.byKey(AdvancedSettingsPage.paperModelRowKey('custom:gpt-4o')),
      findsOneWidget,
    );
    expect(
      find.byKey(AdvancedSettingsPage.paperModelRowKey('custom:gemini-2.5')),
      findsOneWidget,
    );
    expect(
      find.byKey(AdvancedSettingsPage.paperModelRowKey('custom:claude-3-7')),
      findsNothing,
    );
    expect(
      find.byKey(AdvancedSettingsPage.paperModelRowKey('custom:o3-mini')),
      findsNothing,
    );
    expect(
      (await BaseModelSettings.load()).selectedCustomModels,
      const ['gpt-4o', 'gemini-2.5'],
    );
  });
}
