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
    });

    test('paper and assistant single-select are independent', () {
      const s = BaseModelSettings();
      final next = s.selectPaperModel(BaseModelCatalog.sparkLiteId);
      expect(next.paperModelId, BaseModelCatalog.sparkLiteId);
      expect(next.assistantModelId, BaseModelCatalog.sparkId);

      final next2 = next.selectAssistantModel(BaseModelCatalog.sparkLiteId);
      expect(next2.paperModelId, BaseModelCatalog.sparkLiteId);
      expect(next2.assistantModelId, BaseModelCatalog.sparkLiteId);
    });

    test('multi-select grading toggles, guards last model, rebalances & equalizes', () {
      var s = const BaseModelSettings();
      // Cannot deselect the only remaining model.
      s = s.toggleGradingModel(BaseModelCatalog.sparkId);
      expect(s.gradingWeights, {BaseModelCatalog.sparkId: 100});

      // Enable second model -> 50 / 50.
      s = s.toggleGradingModel(BaseModelCatalog.sparkLiteId);
      expect(s.gradingWeights, {
        BaseModelCatalog.sparkId: 50,
        BaseModelCatalog.sparkLiteId: 50,
      });

      // Drag slider to 70% -> companion becomes 30%.
      s = s.setGradingWeight(BaseModelCatalog.sparkId, 70);
      expect(s.gradingWeights, {
        BaseModelCatalog.sparkId: 70,
        BaseModelCatalog.sparkLiteId: 30,
      });

      // Add a third future API model -> total always 100 and all >= 1.
      s = s.toggleGradingModel('deepseek');
      expect(s.gradingWeights.length, 3);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
      expect(s.gradingWeights.values.every((w) => w >= 1), isTrue);

      // Rebalance with 3 models -> total stays 100.
      s = s.setGradingWeight('deepseek', 50);
      expect(s.gradingPercentFor('deepseek'), 50);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);

      // Equalize splits 100 into 34 / 33 / 33.
      s = s.equalizeGradingWeights();
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
      expect(s.gradingWeights.values.every((w) => w == 33 || w == 34), isTrue);

      // Remove spark_lite -> redistributes back to 100.
      s = s.toggleGradingModel(BaseModelCatalog.sparkLiteId);
      expect(s.isGradingModelSelected(BaseModelCatalog.sparkLiteId), isFalse);
      expect(s.gradingWeights.values.fold<int>(0, (a, b) => a + b), 100);
    });

    test('save / load / reset round trip', () async {
      final initial = const BaseModelSettings()
          .selectPaperModel(BaseModelCatalog.sparkLiteId)
          .toggleGradingModel(BaseModelCatalog.sparkLiteId)
          .setGradingWeight(BaseModelCatalog.sparkId, 65)
          .selectAssistantModel(BaseModelCatalog.sparkLiteId);
      await initial.save();

      final loaded = await BaseModelSettings.load();
      expect(loaded.paperModelId, BaseModelCatalog.sparkLiteId);
      expect(loaded.assistantModelId, BaseModelCatalog.sparkLiteId);
      expect(loaded.gradingWeights, {
        BaseModelCatalog.sparkId: 65,
        BaseModelCatalog.sparkLiteId: 35,
      });

      final reset = await BaseModelSettings.reset();
      expect(reset.isDefault, isTrue);
      final afterReset = await BaseModelSettings.load();
      expect(afterReset.isDefault, isTrue);
    });

    test('BaseModelCatalog.mergeWithRemote appends future API models', () {
      final merged = BaseModelCatalog.mergeWithRemote([
        const BaseModelInfo(
          id: BaseModelCatalog.sparkLiteId,
          name: 'Spark Lite',
          subtitle: '讯飞星火轻量版 · lite',
          badge: '可用',
          isUnverified: false,
        ),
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
        BaseModelCatalog.sparkLiteId,
        'deepseek',
      ]);
      expect(merged[1].isUnverified, isFalse);
      expect(
        BaseModelCatalog.forCapability(AiCapability.paperGeneration, merged)
            .map((m) => m.id)
            .toList(),
        [BaseModelCatalog.sparkId, BaseModelCatalog.sparkLiteId],
      );
      expect(
        BaseModelCatalog.forCapability(AiCapability.openGrading, merged)
            .map((m) => m.id)
            .toList(),
        [BaseModelCatalog.sparkId, BaseModelCatalog.sparkLiteId, 'deepseek'],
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
            modelId: BaseModelCatalog.sparkLiteId,
          )
          .toList();
      expect(sent?['model'], BaseModelCatalog.sparkLiteId);
    });

    test('CelstEvaluator sends persisted grading_weights to /api/grade-open', () async {
      final cfg = const BaseModelSettings()
          .toggleGradingModel(BaseModelCatalog.sparkLiteId)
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
        BaseModelCatalog.sparkLiteId: 0.4,
      });
    });
  });

  testWidgets('AdvancedSettingsPage renders 底层模型 subsections and updates state',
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
    expect(find.textContaining('生卷模型'), findsWidgets);
    expect(find.textContaining('评分模型（开放题评分）'), findsWidgets);
    expect(find.textContaining('助手底层模型'), findsWidgets);
    expect(find.text('Spark-X2.6-4B'), findsNWidgets(3));
    expect(find.text('Spark Lite'), findsNWidgets(3));

    // Single-select paper model -> switches paper only, not assistant.
    final paperLite = find.byKey(
      AdvancedSettingsPage.paperModelRowKey(BaseModelCatalog.sparkLiteId),
    );
    await tester.ensureVisible(paperLite);
    await tester.tap(paperLite);
    await tester.pumpAndSettle();
    var saved = await BaseModelSettings.load();
    expect(saved.paperModelId, BaseModelCatalog.sparkLiteId);
    expect(saved.assistantModelId, BaseModelCatalog.sparkId);

    // Multi-select grading model -> enables Spark Lite (50% / 50%) and reveals sliders.
    final gradingLite = find.byKey(
      AdvancedSettingsPage.gradingModelRowKey(BaseModelCatalog.sparkLiteId),
    );
    await tester.ensureVisible(gradingLite);
    await tester.tap(gradingLite);
    await tester.pumpAndSettle();
    expect(find.text('50%'), findsNWidgets(2));
    final sparkSlider = find.byKey(
      AdvancedSettingsPage.gradingSliderKey(BaseModelCatalog.sparkId),
    );
    expect(sparkSlider, findsOneWidget);

    // Adjust slider and then equalize back to 50% / 50%.
    final sliderWidget = tester.widget<Slider>(sparkSlider);
    sliderWidget.onChanged?.call(70.0);
    sliderWidget.onChangeEnd?.call(70.0);
    await tester.pumpAndSettle();
    expect(find.text('70%'), findsOneWidget);
    expect(find.text('30%'), findsOneWidget);

    final equalizeBtn = find.byKey(AdvancedSettingsPage.gradingEqualizeKey);
    await tester.ensureVisible(equalizeBtn);
    await tester.tap(equalizeBtn);
    await tester.pumpAndSettle();
    expect(find.text('50%'), findsNWidgets(2));

    // Single-select assistant model.
    final assistantLite = find.byKey(
      AdvancedSettingsPage.assistantModelRowKey(BaseModelCatalog.sparkLiteId),
    );
    await tester.ensureVisible(assistantLite);
    await tester.tap(assistantLite);
    await tester.pumpAndSettle();
    saved = await BaseModelSettings.load();
    expect(saved.assistantModelId, BaseModelCatalog.sparkLiteId);
  });
}
