import 'dart:typed_data';

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/placeholder_tab_views.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/featured_theme.dart';
import 'package:opencelst/ui/theme/ios_tokens.dart';
import 'package:opencelst/ui/theme/squircle.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';
import 'package:opencelst/ui/widgets/tab_hero_card.dart';

final Uint8List _k1x1PngBytes = Uint8List.fromList(const [
  0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d,
  0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
  0x08, 0x06, 0x00, 0x00, 0x00, 0x1f, 0x15, 0xc4, 0x89, 0x00, 0x00, 0x00,
  0x0d, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9c, 0x63, 0x60, 0xa8, 0xfa, 0xff,
  0x1f, 0x00, 0x04, 0x70, 0x02, 0x79, 0x42, 0x19, 0x5c, 0xd2, 0x00, 0x00,
  0x00, 0x00, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82,
]);

void main() {
  testWidgets(
      'GlassSurface renders in light, dark, and OS high-contrast reduced transparency modes',
      (tester) async {
    for (final spec in [
      (theme: CelstColors.theme(), highContrast: false, label: 'light-full'),
      (theme: CelstColors.darkTheme(), highContrast: false, label: 'dark-full'),
      (theme: CelstColors.theme(), highContrast: true, label: 'light-reduced'),
      (theme: CelstColors.darkTheme(), highContrast: true, label: 'dark-reduced'),
    ]) {
      final ctrl = ThemeController(
        initialMode: spec.theme.brightness == Brightness.dark
            ? ThemeMode.dark
            : ThemeMode.light,
      );
      addTearDown(ctrl.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: spec.theme,
          home: MediaQuery(
            data: MediaQueryData(highContrast: spec.highContrast),
            child: ThemeControllerScope(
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
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: spec.label);
      expect(find.text('玻璃卡片'), findsOneWidget, reason: spec.label);
      expect(
        find.byType(BackdropFilter),
        spec.highContrast ? findsNothing : findsOneWidget,
        reason: spec.label,
      );
    }
  });

  testWidgets(
      'CelstAmbientBackground stays static when disableAnimations or animate=false',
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

  testWidgets('CelstChipStrip renders ChoiceChips and updates selection cleanly',
      (tester) async {
    var selected = 'all';
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: StatefulBuilder(
          builder: (ctx, setState) => Scaffold(
            body: SizedBox(
              width: 320,
              child: CelstChipStrip(
                items: const [
                  CelstChipItem(id: 'all', label: '全部 (48)'),
                  CelstChipItem(id: '2026', label: '2026'),
                  CelstChipItem(id: '2025', label: '2025'),
                  CelstChipItem(id: '2024', label: '2024'),
                  CelstChipItem(id: '2023', label: '2023'),
                ],
                selectedId: selected,
                onSelected: (v) => setState(() => selected = v),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(find.widgetWithText(ChoiceChip, '全部 (48)'), findsOneWidget);
    await tester.tap(find.widgetWithText(ChoiceChip, '2025'));
    await tester.pumpAndSettle();
    expect(selected, '2025');
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'CelstChipStrip and horizontal scrollables never paint a scrollbar under CelstScrollBehavior',
      (tester) async {
    var selected = 'all';
    final years = [
      const CelstChipItem(id: 'all', label: '全部 (48)'),
      for (var y = 2026; y >= 2016; y--) CelstChipItem(id: '$y', label: '$y'),
    ];
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: MediaQuery(
          data: const MediaQueryData(
            size: Size(390, 844),
            padding: EdgeInsets.only(bottom: 34),
          ),
          child: ScrollConfiguration(
            behavior: const CelstScrollBehavior(),
            child: StatefulBuilder(
              builder: (ctx, setState) => Scaffold(
                body: Column(
                  children: [
                    SizedBox(
                      width: 340,
                      child: CelstChipStrip(
                        items: years,
                        selectedId: selected,
                        onSelected: (v) => setState(() => selected = v),
                      ),
                    ),
                    const Expanded(
                      child: SingleChildScrollView(
                        child: SizedBox(height: 1200, width: double.infinity),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Drag the year capsule strip horizontally and verify no scrollbar overlays it.
    await tester.drag(find.byType(CelstChipStrip), const Offset(-260, 0));
    await tester.pump();
    expect(
      find.descendant(
        of: find.byType(CelstChipStrip),
        matching: find.byType(RawScrollbar),
      ),
      findsNothing,
    );
    expect(
      find.descendant(
        of: find.byType(CelstChipStrip),
        matching: find.byType(Scrollbar),
      ),
      findsNothing,
    );

    // Vertical scrollables under CelstScrollBehavior keep the thin iOS scrollbar.
    expect(find.byType(RawScrollbar), findsOneWidget);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'CelstGroupedList, CelstSegmentedControl, and CelstAlertDialog render cleanly',
      (tester) async {
    var selected = 'a';
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: StatefulBuilder(
          builder: (ctx, setState) => Scaffold(
            body: Column(
              children: [
                const CelstGroupedList(
                  header: '通用',
                  children: [
                    CelstGroupedRow(
                      icon: Icons.palette_rounded,
                      title: '外观',
                      subtitle: '浅色与深色模式',
                      showChevron: true,
                    ),
                    CelstGroupedRow(
                      icon: Icons.language_rounded,
                      title: '语言',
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

  testWidgets(
      'AccountPlaceholderView renders 68x68 squircle person icon by default and supports future avatar image + tap',
      (tester) async {
    for (final spec in [
      (theme: CelstColors.theme(), label: 'light'),
      (theme: CelstColors.darkTheme(), label: 'dark'),
    ]) {
      await tester.pumpWidget(
        MaterialApp(
          theme: spec.theme,
          home: const Scaffold(
            body: AccountPlaceholderView(),
          ),
        ),
      );
      await tester.pump();
      expect(tester.takeException(), isNull, reason: spec.label);

      final leading = find.byKey(CelstTabHeroCard.leadingKey);
      expect(leading, findsOneWidget, reason: spec.label);
      final rect = tester.getRect(leading);
      expect(rect.width, closeTo(68.0, 0.5), reason: spec.label);
      expect(rect.height, closeTo(68.0, 0.5), reason: spec.label);
      expect(
        find.descendant(
          of: leading,
          matching: find.byIcon(Icons.person_rounded),
        ),
        findsOneWidget,
        reason: spec.label,
      );
    }

    var tapped = 0;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: AccountPlaceholderView(
            avatarImage: MemoryImage(_k1x1PngBytes),
            onAvatarTap: () => tapped++,
          ),
        ),
      ),
    );
    await tester.pump();
    expect(tester.takeException(), isNull);

    final leading = find.byKey(CelstTabHeroCard.leadingKey);
    expect(leading, findsOneWidget);
    final rect = tester.getRect(leading);
    expect(rect.width, closeTo(68.0, 0.5));
    expect(rect.height, closeTo(68.0, 0.5));
    expect(
      find.descendant(of: leading, matching: find.byType(Image)),
      findsOneWidget,
    );

    await tester.tap(leading);
    await tester.pump(const Duration(milliseconds: 240));
    expect(tapped, 1);
    expect(tester.takeException(), isNull);
  });

  testWidgets('GlassButton and ElevatedButton.icon center labels horizontally and vertically',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Center(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                SizedBox(
                  height: IosSpacing.s44,
                  child: ElevatedButton.icon(
                    onPressed: () {},
                    icon: const Icon(Icons.mic_none_rounded, size: 18),
                    label: const Text('前往首页模考'),
                  ),
                ),
                const SizedBox(height: 12),
                GlassButton(
                  onPressed: () {},
                  variant: GlassButtonVariant.filled,
                  child: const Text('居中测试'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    final iconBtnRect = tester.getRect(
      find.ancestor(
        of: find.text('前往首页模考'),
        matching: find.bySubtype<ElevatedButton>(),
      ),
    );
    final iconTextRect = tester.getRect(find.text('前往首页模考'));
    expect((iconBtnRect.center.dy - iconTextRect.center.dy).abs(), lessThanOrEqualTo(2.0));

    final glassRect = tester.getRect(find.widgetWithText(ElevatedButton, '居中测试'));
    final glassTextRect = tester.getRect(find.text('居中测试'));
    expect((glassRect.center.dx - glassTextRect.center.dx).abs(), lessThanOrEqualTo(2.0));
    expect((glassRect.center.dy - glassTextRect.center.dy).abs(), lessThanOrEqualTo(2.0));
  });

  testWidgets(
      'CelstTabHeroBadge.logo renders deep-sea blue gradient and micro-glow with exact 68x68 / 56x56 geometry in light and dark themes',
      (tester) async {
    for (final spec in [
      (theme: CelstColors.theme(), isDark: false, label: 'light'),
      (theme: CelstColors.darkTheme(), isDark: true, label: 'dark'),
    ]) {
      await tester.pumpWidget(
        MaterialApp(
          theme: spec.theme,
          home: Scaffold(
            body: Center(
              child: CelstTabHeroCard(
                leading: CelstTabHeroBadge.logo(
                  child: Image(
                    image: MemoryImage(_k1x1PngBytes),
                    width: 56,
                    height: 56,
                    fit: BoxFit.contain,
                  ),
                ),
                title: 'OpenCELST',
                subtitle: '广东省普通高考英语听说模拟',
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: spec.label);

      final leading = find.byKey(CelstTabHeroCard.leadingKey);
      expect(leading, findsOneWidget, reason: spec.label);
      final leadingRect = tester.getRect(leading);
      expect(leadingRect.width, closeTo(68.0, 0.5), reason: spec.label);
      expect(leadingRect.height, closeTo(68.0, 0.5), reason: spec.label);

      final imgFinder = find.descendant(of: leading, matching: find.byType(Image));
      expect(imgFinder, findsOneWidget, reason: spec.label);
      final imgRect = tester.getRect(imgFinder);
      expect(imgRect.width, closeTo(56.0, 0.5), reason: spec.label);
      expect(imgRect.height, closeTo(56.0, 0.5), reason: spec.label);

      expect(
        find.descendant(of: leading, matching: find.byType(BackdropFilter)),
        findsNothing,
        reason: spec.label,
      );

      final containerFinder = find.descendant(
        of: find.byType(CelstTabHeroBadge),
        matching: find.byType(Container),
      );
      expect(containerFinder, findsOneWidget, reason: spec.label);
      final container = tester.widget<Container>(containerFinder);

      final decoration = container.decoration as ShapeDecoration;
      final gradient = decoration.gradient as LinearGradient;
      expect(
        gradient.colors,
        spec.isDark
            ? const [
                IosColors.logoBadgeDarkStart,
                IosColors.logoBadgeDarkMid,
                IosColors.logoBadgeDarkEnd,
              ]
            : const [
                IosColors.logoBadgeLightStart,
                IosColors.logoBadgeLightMid,
                IosColors.logoBadgeLightEnd,
              ],
        reason: spec.label,
      );
      expect(decoration.shadows, isNotNull, reason: spec.label);
      expect(decoration.shadows!.length, greaterThanOrEqualTo(2), reason: spec.label);

      final fgDecoration = container.foregroundDecoration as ShapeDecoration;
      final fgShape = fgDecoration.shape as ContinuousRectangleBorder;
      final rimColor = fgShape.side.color;
      expect(rimColor.a, greaterThan(0), reason: spec.label);
      expect(
        rimColor.toARGB32() & 0x00FFFFFF,
        IosColors.logoBadgeGlowRim.toARGB32() & 0x00FFFFFF,
        reason: spec.label,
      );
    }
  });

  testWidgets(
      'Page transitions keep root ambient background separated with split-clip and zero opaque slabs',
      (tester) async {
    for (final spec in [
      (
        theme: CelstColors.theme(),
        canvasBg: CelstPalette.light.canvasBg,
        label: 'normal-light',
      ),
      (
        theme: CelstColors.darkTheme(),
        canvasBg: CelstPalette.dark.canvasBg,
        label: 'normal-dark',
      ),
      (
        theme: CelstColors.theme(featuredTheme: FeaturedThemeConfig.newYear2027),
        canvasBg: FeaturedThemeConfig.newYear2027.light.canvasBg,
        label: 'featured-light',
      ),
      (
        theme: CelstColors.darkTheme(featuredTheme: FeaturedThemeConfig.newYear2027),
        canvasBg: FeaturedThemeConfig.newYear2027.dark.canvasBg,
        label: 'featured-dark',
      ),
    ]) {
      final navKey = GlobalKey<NavigatorState>();
      Finder opaqueCanvasBoxes() => find.descendant(
            of: find.byType(Navigator),
            matching: find.byWidgetPredicate((w) {
              if (w is! DecoratedBox) return false;
              final d = w.decoration;
              return d is BoxDecoration && d.color == spec.canvasBg;
            }),
          );
      Finder opaqueCanvasMaterials() => find.descendant(
            of: find.byType(Navigator),
            matching: find.byWidgetPredicate(
              (w) => w is Material && w.color == spec.canvasBg,
            ),
          );
      Finder transitionSplitClips() => find.descendant(
            of: find.byType(Navigator),
            matching: find.byWidgetPredicate(
              (w) => w is ClipRect && w.clipper != null,
            ),
          );

      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('transitions-${spec.label}'),
          navigatorKey: navKey,
          theme: spec.theme,
          builder: (context, child) => CelstAmbientBackground(
            animate: true,
            child: child ?? const SizedBox.shrink(),
          ),
          home: const Scaffold(
            body: Center(child: Text('Root Home')),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: root route must not cover CelstAmbientBackground',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: root route Material must stay transparent',
      );
      expect(transitionSplitClips(), findsNothing, reason: '${spec.label}: settled root');

      navKey.currentState!.push(
        MaterialPageRoute<void>(
          builder: (_) => const Scaffold(
            backgroundColor: Colors.transparent,
            body: Center(child: Text('Pushed Detail')),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: pushing route must keep root ambient background transparent',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: pushing route Material must stay transparent',
      );
      expect(
        transitionSplitClips(),
        findsWidgets,
        reason: '${spec.label}: pushing route must split-clip outgoing route cleanly',
      );

      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: settled pushed route must stay transparent',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: settled pushed route Material must stay transparent',
      );

      navKey.currentState!.pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: popping route must keep root ambient background transparent',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: popping route Material must stay transparent',
      );
      expect(
        transitionSplitClips(),
        findsWidgets,
        reason: '${spec.label}: popping route must split-clip outgoing route cleanly',
      );

      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: settled root route after pop must stay transparent',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: settled root route Material after pop must stay transparent',
      );
      expect(transitionSplitClips(), findsNothing, reason: '${spec.label}: settled after pop');

      // Mid-flight interrupted push -> pop must stay transparent and dispose cleanly.
      navKey.currentState!.push(
        MaterialPageRoute<void>(
          builder: (_) => const Scaffold(
            backgroundColor: Colors.transparent,
            body: Center(child: Text('Interrupted Detail')),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      navKey.currentState!.pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 60));
      expect(
        opaqueCanvasBoxes(),
        findsNothing,
        reason: '${spec.label}: interrupted push->pop must keep ambient background transparent',
      );
      expect(
        opaqueCanvasMaterials(),
        findsNothing,
        reason: '${spec.label}: interrupted push->pop Material must stay transparent',
      );
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(transitionSplitClips(), findsNothing, reason: '${spec.label}: settled after interrupt');
      expect(tester.takeException(), isNull, reason: spec.label);
    }
  });

  testWidgets(
      'Top-level route switch curves overlap without a blank zero-opacity gap',
      (tester) async {
    for (var i = 0; i <= 20; i++) {
      final t = i / 20.0;
      final inOpacity = kCelstRouteSwitchInCurve.transform(t);
      final outOpacity = 1.0 - kCelstRouteSwitchOutCurve.transform(t);
      final maxOpacity = inOpacity > outOpacity ? inOpacity : outOpacity;
      expect(
        maxOpacity,
        greaterThanOrEqualTo(0.5),
        reason: 'Route switch gap at t=$t (in=$inOpacity, out=$outOpacity)',
      );
    }

    final routeKey = ValueNotifier<String>('home');
    addTearDown(routeKey.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: CelstAmbientBackground(
          animate: false,
          child: ValueListenableBuilder<String>(
            valueListenable: routeKey,
            builder: (context, value, _) => AnimatedSwitcher(
              duration: kCelstRouteSwitchDuration,
              switchInCurve: kCelstRouteSwitchInCurve,
              switchOutCurve: kCelstRouteSwitchOutCurve,
              transitionBuilder: (child, anim) =>
                  FadeTransition(opacity: anim, child: child),
              child: KeyedSubtree(
                key: ValueKey(value),
                child: Scaffold(
                  body: Center(child: Text(value)),
                ),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    routeKey.value = 'exam';
    await tester.pump();
    await tester.pump(kCelstRouteSwitchDuration ~/ 2);

    final fades = tester.widgetList<FadeTransition>(find.byType(FadeTransition));
    expect(fades.length, greaterThanOrEqualTo(2));
    var maxFade = 0.0;
    for (final fade in fades) {
      if (fade.opacity.value > maxFade) {
        maxFade = fade.opacity.value;
      }
    }
    expect(
      maxFade,
      greaterThanOrEqualTo(0.5),
      reason: 'Midpoint FadeTransition opacities must not dip to blank zero',
    );
    await tester.pumpAndSettle();
    expect(find.text('exam'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  test('resolveAmbientFireworksEnabled defaults on for featured fireworks and honors explicit disable', () {
    final nyLight = CelstColors.theme(
      featuredTheme: FeaturedThemeConfig.newYear2027,
    ).extension<CelstPalette>()!;
    expect(resolveAmbientFireworksEnabled(nyLight, running: true), isTrue);
    expect(resolveAmbientFireworksEnabled(nyLight, running: false), isFalse);

    final customTheme = FeaturedThemeConfig(
      id: 'autumn_gala',
      name: '庆典',
      badge: '限定',
      motif: 'none',
      effects: const [],
      fireworks: const FeaturedFireworksConfig(enabled: true),
      light: FeaturedThemeConfig.newYear2027.light,
      dark: FeaturedThemeConfig.newYear2027.dark,
    );
    final customPalette = CelstColors.darkTheme(
      featuredTheme: customTheme,
    ).extension<CelstPalette>()!;
    expect(resolveAmbientFireworksEnabled(customPalette, running: true), isTrue);

    final disabledTheme = FeaturedThemeConfig(
      id: 'new_year_2027',
      name: '元旦限定',
      badge: '2027 元旦',
      motif: 'new_year_fireworks',
      effects: const ['lanterns', 'fireworks', 'embers'],
      fireworks: const FeaturedFireworksConfig(enabled: false),
      light: FeaturedThemeConfig.newYear2027.light,
      dark: FeaturedThemeConfig.newYear2027.dark,
    );
    final disabledPalette = CelstColors.theme(
      featuredTheme: disabledTheme,
    ).extension<CelstPalette>()!;
    expect(resolveAmbientFireworksEnabled(disabledPalette, running: true), isFalse);

    final plainPalette = CelstColors.theme().extension<CelstPalette>()!;
    expect(resolveAmbientFireworksEnabled(plainPalette, running: true), isFalse);
  });

  testWidgets('CelstAmbientBackground renders featured fireworks cleanly in light and dark modes',
      (tester) async {
    for (final spec in [
      (
        label: 'light',
        theme: CelstColors.theme(featuredTheme: FeaturedThemeConfig.newYear2027),
      ),
      (
        label: 'dark',
        theme: CelstColors.darkTheme(featuredTheme: FeaturedThemeConfig.newYear2027),
      ),
    ]) {
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('fw-${spec.label}'),
          theme: spec.theme,
          home: const CelstAmbientBackground(
            animate: true,
            child: Scaffold(
              backgroundColor: Colors.transparent,
              body: Center(child: Text('烟花测试')),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 160));
      await tester.pump(const Duration(milliseconds: 500));
      expect(tester.takeException(), isNull, reason: spec.label);
      expect(find.text('烟花测试'), findsOneWidget, reason: spec.label);
    }
  });

  testWidgets('CelstAmbientBackground renders all server-pushed effects cleanly in light and dark modes',
      (tester) async {
    final cases = <List<String>>[
      ['snow'],
      ['petals'],
      ['stars'],
      ['aurora', 'stars'],
      ['confetti'],
      ['bubbles'],
      [],
    ];
    for (final effects in cases) {
      final cfg = FeaturedThemeConfig(
        id: 'new_year_override_check',
        name: '限定',
        badge: '限定',
        motif: 'new_year_fireworks',
        effects: effects,
        hasExplicitEffects: true,
        particles: const FeaturedParticlesConfig(
          colors: [Color(0xFF64D2FF), Color(0xFFFFD60A)],
          opacityLight: 0.65,
          opacityDark: 0.80,
          speed: 1.1,
        ),
        light: FeaturedThemeConfig.newYear2027.light,
        dark: FeaturedThemeConfig.newYear2027.dark,
      );
      final palLight = CelstColors.theme(featuredTheme: cfg).extension<CelstPalette>()!;
      expect(
        resolveAmbientFireworksEnabled(palLight, running: true),
        effects.contains('fireworks'),
      );
      for (final isDark in [false, true]) {
        await tester.pumpWidget(
          MaterialApp(
            key: ValueKey('fx-${effects.join('_')}-$isDark'),
            theme: isDark
                ? CelstColors.darkTheme(featuredTheme: cfg)
                : CelstColors.theme(featuredTheme: cfg),
            home: const CelstAmbientBackground(
              animate: true,
              child: Scaffold(
                backgroundColor: Colors.transparent,
                body: Center(child: Text('FX')),
              ),
            ),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 120));
        expect(tester.takeException(), isNull);
        expect(find.text('FX'), findsOneWidget);
      }
    }
  });

  testWidgets(
      'Page transitions preserve underlying stateful route without unmount or blank reset',
      (tester) async {
    for (final spec in [
      (label: 'normal-light', theme: CelstColors.theme()),
      (label: 'normal-dark', theme: CelstColors.darkTheme()),
      (
        label: 'featured-light',
        theme: CelstColors.theme(featuredTheme: FeaturedThemeConfig.newYear2027),
      ),
      (
        label: 'featured-dark',
        theme:
            CelstColors.darkTheme(featuredTheme: FeaturedThemeConfig.newYear2027),
      ),
    ]) {
      final navKey = GlobalKey<NavigatorState>();
      final rootCounters = _ProbeCounters();
      final route2Counters = _ProbeCounters();
      final route3Counters = _ProbeCounters();

      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('state-preserve-${spec.label}'),
          navigatorKey: navKey,
          theme: spec.theme,
          builder: (context, child) => CelstAmbientBackground(
            animate: true,
            child: child ?? const SizedBox.shrink(),
          ),
          home: Scaffold(
            body: _TransitionStateProbe(
              label: 'Root',
              counters: rootCounters,
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: root mounted');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: root alive');

      // Mutate root state to ensure state survives transitions.
      await tester.tap(find.text('Root:0'));
      await tester.pump();
      expect(find.text('Root:1'), findsOneWidget, reason: spec.label);

      // Push Route 2 over Root.
      navKey.currentState!.push(
        MaterialPageRoute<void>(
          builder: (_) => Scaffold(
            backgroundColor: Colors.transparent,
            body: _TransitionStateProbe(
              label: 'Route2',
              counters: route2Counters,
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(
        rootCounters.initCount,
        1,
        reason: '${spec.label}: root not remounted during push',
      );
      expect(
        rootCounters.disposeCount,
        0,
        reason: '${spec.label}: root not disposed during push',
      );

      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(
        rootCounters.initCount,
        1,
        reason: '${spec.label}: root not remounted after push settles',
      );
      expect(
        rootCounters.disposeCount,
        0,
        reason: '${spec.label}: root not disposed after push settles',
      );
      expect(route2Counters.initCount, 1, reason: '${spec.label}: route2 mounted');
      expect(route2Counters.disposeCount, 0, reason: '${spec.label}: route2 alive');

      await tester.tap(find.text('Route2:0'));
      await tester.pump();
      expect(find.text('Route2:1'), findsOneWidget, reason: spec.label);

      // Push Route 3 over Route 2.
      navKey.currentState!.push(
        MaterialPageRoute<void>(
          builder: (_) => Scaffold(
            backgroundColor: Colors.transparent,
            body: _TransitionStateProbe(
              label: 'Route3',
              counters: route3Counters,
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: push3 root init');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: push3 root dispose');
      expect(route2Counters.initCount, 1, reason: '${spec.label}: push3 r2 init');
      expect(route2Counters.disposeCount, 0, reason: '${spec.label}: push3 r2 dispose');

      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: settled3 root init');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: settled3 root dispose');
      expect(route2Counters.initCount, 1, reason: '${spec.label}: settled3 r2 init');
      expect(route2Counters.disposeCount, 0, reason: '${spec.label}: settled3 r2 dispose');

      // Pop Route 3 back to Route 2.
      navKey.currentState!.pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(route2Counters.initCount, 1, reason: '${spec.label}: after pop3 r2 init');
      expect(route2Counters.disposeCount, 0, reason: '${spec.label}: after pop3 r2 dispose');
      expect(find.text('Route2:1'), findsOneWidget, reason: '${spec.label}: r2 state kept');

      // Pop Route 2 back to Root.
      navKey.currentState!.pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: popping r2 root init');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: popping r2 root dispose');

      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: settled pop2 root init');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: settled pop2 root dispose');
      expect(find.text('Root:1'), findsOneWidget, reason: '${spec.label}: root state kept');

      // Interrupted push -> 80ms -> pop -> settle.
      final interruptCounters = _ProbeCounters();
      navKey.currentState!.push(
        MaterialPageRoute<void>(
          builder: (_) => Scaffold(
            backgroundColor: Colors.transparent,
            body: _TransitionStateProbe(
              label: 'Interrupt',
              counters: interruptCounters,
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      navKey.currentState!.pop();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 60));
      await tester.pump(const Duration(milliseconds: 500));
      await tester.pump(const Duration(milliseconds: 50));
      expect(rootCounters.initCount, 1, reason: '${spec.label}: interrupt root init');
      expect(rootCounters.disposeCount, 0, reason: '${spec.label}: interrupt root dispose');
      expect(find.text('Root:1'), findsOneWidget, reason: '${spec.label}: interrupt root state');
      expect(tester.takeException(), isNull, reason: spec.label);
    }
  });

  testWidgets(
      'Windows mouse clicks work on full button capsule edges with micro-jitter inside scrollables',
      (tester) async {
    const behavior = CelstScrollBehavior();
    expect(behavior.dragDevices, isNot(contains(PointerDeviceKind.mouse)));

    var filledTaps = 0;
    var glassTaps = 0;
    var tintedTaps = 0;
    var elevatedTaps = 0;
    var outlinedTaps = 0;

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        scrollBehavior: behavior,
        home: Scaffold(
          body: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                GlassButton(
                  key: const ValueKey('win-filled'),
                  variant: GlassButtonVariant.filled,
                  onPressed: () => filledTaps++,
                  child: const Text('确认'),
                ),
                const SizedBox(height: 16),
                GlassButton(
                  key: const ValueKey('win-glass'),
                  variant: GlassButtonVariant.glass,
                  onPressed: () => glassTaps++,
                  child: const Text('取消'),
                ),
                const SizedBox(height: 16),
                GlassButton(
                  key: const ValueKey('win-tinted'),
                  variant: GlassButtonVariant.filled,
                  tintColor: const Color(0xFF34C759),
                  onPressed: () => tintedTaps++,
                  child: const Text('开始'),
                ),
                const SizedBox(height: 16),
                ElevatedButton(
                  key: const ValueKey('win-elevated'),
                  onPressed: () => elevatedTaps++,
                  child: const Text('提交'),
                ),
                const SizedBox(height: 16),
                OutlinedButton(
                  key: const ValueKey('win-outlined'),
                  onPressed: () => outlinedTaps++,
                  child: const Text('更多'),
                ),
                const SizedBox(height: 900),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    Future<void> mouseClickEdgeWithJitter(Key key) async {
      final rect = tester.getRect(find.byKey(key));
      final edge = Offset(rect.left + 12, rect.top + 8);
      final gesture = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await gesture.down(edge);
      await tester.pump();
      await gesture.moveTo(edge + const Offset(3, 3));
      await tester.pump();
      await gesture.up();
      await tester.pumpAndSettle();
    }

    await mouseClickEdgeWithJitter(const ValueKey('win-filled'));
    await mouseClickEdgeWithJitter(const ValueKey('win-glass'));
    await mouseClickEdgeWithJitter(const ValueKey('win-tinted'));
    await mouseClickEdgeWithJitter(const ValueKey('win-elevated'));
    await mouseClickEdgeWithJitter(const ValueKey('win-outlined'));

    // Also verify extreme outer edge click (transformHitTests: false on PressableScale)
    final filledRect = tester.getRect(find.byKey(const ValueKey('win-filled')));
    final extremeEdge = Offset(filledRect.left + 2, filledRect.center.dy);
    final edgeGesture = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await edgeGesture.down(extremeEdge);
    await tester.pump(const Duration(milliseconds: 80));
    await edgeGesture.up();
    await tester.pumpAndSettle();

    expect(filledTaps, 2);
    expect(glassTaps, 1);
    expect(tintedTaps, 1);
    expect(elevatedTaps, 1);
    expect(outlinedTaps, 1);
    expect(tester.takeException(), isNull);
  });
}

class _ProbeCounters {
  int initCount = 0;
  int disposeCount = 0;
}

class _TransitionStateProbe extends StatefulWidget {
  final String label;
  final _ProbeCounters counters;

  const _TransitionStateProbe({
    required this.label,
    required this.counters,
  });

  @override
  State<_TransitionStateProbe> createState() => _TransitionStateProbeState();
}

class _TransitionStateProbeState extends State<_TransitionStateProbe> {
  int _value = 0;

  @override
  void initState() {
    super.initState();
    widget.counters.initCount++;
  }

  @override
  void dispose() {
    widget.counters.disposeCount++;
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Center(
      child: GestureDetector(
        onTap: () => setState(() => _value++),
        child: Text('${widget.label}:$_value'),
      ),
    );
  }
}
