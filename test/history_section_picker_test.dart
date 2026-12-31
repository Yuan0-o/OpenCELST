import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/ui/screens/history_tab_view.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets(
      'empty history section training button opens picker for Part A / B / C in light & dark themes',
      (tester) async {
    tester.view.physicalSize = const Size(430, 932);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final store = ExamHistoryStore();
    addTearDown(store.dispose);
    await store.bindUser('local', syncRemote: false);

    final choices = <(String label, ExamSection expected)>[
      ('Part A · 模仿朗读', ExamSection.partA),
      ('Part B · 角色扮演', ExamSection.partB),
      ('Part C · 故事复述', ExamSection.partC),
    ];

    for (final spec in <(String name, ThemeData theme)>[
      ('light', CelstColors.theme()),
      ('dark', CelstColors.darkTheme()),
    ]) {
      final selected = <ExamSection>[];
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('picker-${spec.$1}'),
          theme: spec.$2,
          home: Scaffold(
            body: HistoryTabView(
              historyStore: store,
              isActive: false,
              onTrainSection: selected.add,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      for (var i = 0; i < choices.length; i++) {
        final (label, expected) = choices[i];
        await tester.tap(find.text('前往板块特训'));
        await tester.pumpAndSettle();

        expect(selected.length, i, reason: '${spec.$1} before tapping $label');
        expect(find.text('选择特训板块'), findsOneWidget);
        expect(find.text('Part A · 模仿朗读'), findsOneWidget);
        expect(find.text('Part B · 角色扮演'), findsOneWidget);
        expect(find.text('Part C · 故事复述'), findsOneWidget);

        await tester.tap(find.text(label));
        await tester.pumpAndSettle();

        expect(tester.takeException(), isNull, reason: '${spec.$1}-$label');
        expect(find.text('选择特训板块'), findsNothing);
        expect(selected.length, i + 1);
        expect(selected.last, expected);
      }
    }
  });

  testWidgets('dismissing section picker barrier does not trigger navigation',
      (tester) async {
    tester.view.physicalSize = const Size(430, 932);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final store = ExamHistoryStore();
    addTearDown(store.dispose);
    await store.bindUser('local', syncRemote: false);

    final selected = <ExamSection>[];
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: HistoryTabView(
            historyStore: store,
            isActive: false,
            onTrainSection: selected.add,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text('前往板块特训'));
    await tester.pumpAndSettle();
    expect(find.text('选择特训板块'), findsOneWidget);

    await tester.tapAt(const Offset(10, 10));
    await tester.pumpAndSettle();

    expect(tester.takeException(), isNull);
    expect(find.text('选择特训板块'), findsNothing);
    expect(selected, isEmpty);
  });
}
