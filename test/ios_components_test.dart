import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/ios_tokens.dart';
import 'package:opencelst/ui/theme/squircle.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';

void main() {
  testWidgets('GlassSurface renders in light, dark, and reduced transparency modes',
      (tester) async {
    for (final spec in [
      (theme: CelstColors.theme(), reduce: false, label: 'light-full'),
      (theme: CelstColors.darkTheme(), reduce: false, label: 'dark-full'),
      (theme: CelstColors.theme(), reduce: true, label: 'light-reduced'),
      (theme: CelstColors.darkTheme(), reduce: true, label: 'dark-reduced'),
    ]) {
      final ctrl = ThemeController(
        initialMode: spec.theme.brightness == Brightness.dark
            ? ThemeMode.dark
            : ThemeMode.light,
        initialReduceTransparency: spec.reduce,
      );
      addTearDown(ctrl.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: spec.theme,
          home: ThemeControllerScope(
            controller: ctrl,
            child: Scaffold(
              body: Center(
                child: GlassSurface(
                  material: GlassMaterial.regular,
                  shape: CelstShape.squircle(IosRadius.lg),
                  glow: CelstColors.bluePrimary.withValues(alpha: 0.2),
                  padding: const EdgeInsets.all(16),
                  child: const Text('玻璃卡片'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: spec.label);
      expect(find.text('玻璃卡片'), findsOneWidget, reason: spec.label);
      expect(
        find.byType(BackdropFilter),
        spec.reduce ? findsNothing : findsOneWidget,
        reason: spec.label,
      );
    }
  });

  testWidgets('CelstAmbientBackground stays static when disableAnimations or animate=false',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const MediaQuery(
          data: MediaQueryData(disableAnimations: true),
          child: CelstAmbientBackground(
            animate: true,
            child: Text('静态背景'),
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('静态背景'), findsOneWidget);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: const CelstAmbientBackground(
          animate: false,
          child: Text('考试静止'),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('考试静止'), findsOneWidget);
  });

  testWidgets('GlassButton keeps standard Button types for finder compatibility',
      (tester) async {
    var filledTaps = 0;
    var glassTaps = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Column(
            children: [
              GlassButton(
                onPressed: () => filledTaps++,
                variant: GlassButtonVariant.filled,
                size: GlassButtonSize.large,
                child: const Text('主按钮'),
              ),
              GlassButton(
                onPressed: () => glassTaps++,
                variant: GlassButtonVariant.glass,
                child: const Text('次按钮'),
              ),
              const GlassButton(
                onPressed: null,
                variant: GlassButtonVariant.plain,
                child: Text('禁用'),
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    await tester.tap(find.widgetWithText(ElevatedButton, '主按钮'));
    await tester.tap(find.widgetWithText(OutlinedButton, '次按钮'));
    await tester.pump(const Duration(milliseconds: 250));
    expect(filledTaps, 1);
    expect(glassTaps, 1);
    expect(find.widgetWithText(TextButton, '禁用'), findsOneWidget);
  });

  testWidgets('CelstGroupedList, CelstSegmentedControl, and CelstAlertDialog render cleanly',
      (tester) async {
    var selected = 'a';
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: StatefulBuilder(
          builder: (ctx, setState) => Scaffold(
            body: Column(
              children: [
                CelstGroupedList(
                  header: '通用',
                  children: const [
                    CelstGroupedRow(
                      icon: Icons.palette_rounded,
                      title: '外观',
                      subtitle: '浅色与深色模式',
                      showChevron: true,
                    ),
                    CelstGroupedRow(
                      icon: Icons.blur_off_rounded,
                      title: '减少透明度',
                    ),
                  ],
                ),
                CelstSegmentedControl<String>(
                  segments: const [
                    CelstSegment(value: 'a', label: '选项A'),
                    CelstSegment(value: 'b', label: '选项B'),
                  ],
                  value: selected,
                  onChanged: (v) => setState(() => selected = v),
                ),
                ElevatedButton(
                  onPressed: () {
                    showDialog<void>(
                      context: ctx,
                      builder: (dCtx) => CelstAlertDialog(
                        title: const Text('提示标题'),
                        content: const Text('提示内容'),
                        actions: [
                          CelstAlertAction(
                            label: const Text('取消'),
                            onPressed: () => Navigator.of(dCtx).pop(),
                          ),
                          CelstAlertAction(
                            label: const Text('确定'),
                            isDestructive: true,
                            isDefault: true,
                            onPressed: () => Navigator.of(dCtx).pop(),
                          ),
                        ],
                      ),
                    );
                  },
                  child: const Text('打开弹窗'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(find.text('通用'), findsOneWidget);
    expect(find.text('外观'), findsOneWidget);

    await tester.tap(find.widgetWithText(InkWell, '选项B'));
    await tester.pump(const Duration(milliseconds: 260));
    expect(selected, 'b');

    await tester.tap(find.text('打开弹窗'));
    await tester.pump(const Duration(milliseconds: 260));
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('提示标题'), findsOneWidget);
    await tester.tap(find.text('确定'));
    await tester.pump(const Duration(milliseconds: 260));
    expect(find.byType(AlertDialog), findsNothing);
  });
}
