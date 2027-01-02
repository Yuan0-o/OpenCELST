import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/ui/ios/celst_ambient_background.dart';
import 'package:opencelst/ui/ios/vector_draw_engine.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/featured_theme.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('ThemeController clears active featured theme on backend null and reactivates on push', () async {
    SharedPreferences.setMockInitialValues({});
    Map<String, dynamic>? serverTheme = FeaturedThemeConfig.newYear2027.toJson();
    final client = MockClient((req) async {
      return http.Response(
        jsonEncode({'ok': true, 'theme': serverTheme}),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });
    addTearDown(client.close);

    final tc = ThemeController(
      initialFeaturedTheme: FeaturedThemeConfig.newYear2027,
      httpClient: client,
    );
    addTearDown(tc.dispose);

    // Backend disables featured theme -> falls back to null (default light/dark)
    serverTheme = null;
    await tc.refreshFeaturedTheme('https://api.opencelst.cv');
    expect(tc.featuredTheme, isNull);
    expect(tc.activeFeaturedTheme, isNull);

    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString(ThemeController.featuredCachePrefsKey), 'none');

    // Reload preserves off state
    final reloaded = ThemeController();
    await reloaded.load();
    expect(reloaded.featuredTheme, isNull);
    reloaded.dispose();

    // Backend pushes Dragon Boat zongzi theme -> immediately reactivates
    serverTheme = {
      ...FeaturedThemeConfig.newYear2027.toJson(),
      'id': 'dragon_boat',
      'name': '端午安康',
      'badge': '端午',
      'effects': ['particles'],
      'particleSpec': {
        'shape': 'zongzi',
        'colors': ['#15803D', '#16A34A'],
        'minSize': 14,
        'maxSize': 24,
      },
    };
    await tc.refreshFeaturedTheme('https://api.opencelst.cv');
    expect(tc.featuredTheme?.id, 'dragon_boat');
    expect(tc.activeFeaturedTheme?.displayLabel, '端午安康');
  });

  testWidgets('SettingsPage hides featured theme row when backend disables it', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final auth = AuthController();
    addTearDown(auth.dispose);

    Map<String, dynamic>? serverTheme = FeaturedThemeConfig.newYear2027.toJson();
    final client = MockClient((req) async {
      return http.Response(
        jsonEncode({'ok': true, 'theme': serverTheme}),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });
    addTearDown(client.close);

    final tc = ThemeController(
      initialFeaturedTheme: FeaturedThemeConfig.newYear2027,
      httpClient: client,
    );
    addTearDown(tc.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(featuredTheme: tc.activeFeaturedTheme),
        home: SettingsPage(
          authController: auth,
          themeController: tc,
          isWeb: false,
        ),
      ),
    );
    await tester.pump();
    expect(find.byKey(SettingsPage.featuredThemeSwitchKey), findsOneWidget);
    expect(find.text('特色主题•元旦限定'), findsOneWidget);

    serverTheme = null;
    await tc.refreshFeaturedTheme('https://api.opencelst.cv');
    await tester.pump();
    expect(find.byKey(SettingsPage.featuredThemeSwitchKey), findsNothing);
    expect(find.text('特色主题'), findsNothing);

    serverTheme = {
      ...FeaturedThemeConfig.newYear2027.toJson(),
      'id': 'dragon_boat',
      'name': '端午安康',
    };
    await tc.refreshFeaturedTheme('https://api.opencelst.cv');
    await tester.pump();
    expect(find.byKey(SettingsPage.featuredThemeSwitchKey), findsOneWidget);
    expect(find.text('特色主题•端午安康'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  test('parseSvgPathData parses all standard commands and degrades safely on malformed input', () {
    final p = parseSvgPathData(
      'M0 0 L10 0 H15 V10 C15 15,5 15,5 10 S-5 5,0 0 Q2 2 4 0 T8 0 A4 4 0 1 1 12 4 Z',
    );
    final bounds = p.getBounds();
    expect(bounds.width, greaterThan(0));
    expect(bounds.height, greaterThan(0));

    final rel = parseSvgPathData('m2,2 l3-4 h2 v-3 c1,1 2-1 3,0 q1-2 2,0 a2,2 0 012,2 z');
    expect(rel.getBounds().isEmpty, isFalse);

    final sci = parseSvgPathData('M1e-1 2.5E0 L10e0 5.0 Z');
    expect(sci.getBounds().width, greaterThan(5));

    // Malformed strings never throw
    expect(() => parseSvgPathData(''), returnsNormally);
    expect(() => parseSvgPathData('M10 ABC L'), returnsNormally);
    expect(() => parseSvgPathData('A10 10 0 9 9 20 20'), returnsNormally);
  });

  testWidgets('CelstAmbientBackground renders zongzi, customDraw commands, particleLayers, and customCanvas cleanly', (tester) async {
    final themeCfg = FeaturedThemeConfig.fromJson({
      'id': 'custom_draw_showcase',
      'name': '自由绘制',
      'badge': '定制',
      'motif': 'none',
      'effects': ['particles'],
      'particleLayers': [
        {
          'shape': 'zongzi',
          'colors': ['#15803D', '#16A34A', '#059669'],
          'minSize': 14,
          'maxSize': 24,
          'speed': 0.85,
          'direction': 'down',
        },
        {
          'direction': 'up',
          'wind': 10,
          'scalePulse': 0.15,
          'colors': ['#FF453A', '#FFD60A'],
          'minSize': 10,
          'maxSize': 18,
          'customDraw': {
            'viewBox': [0, 0, 24, 24],
            'commands': [
              {
                'type': 'path',
                'd': 'M12 2L22 20H2Z',
                'fill': r'$particle',
                'stroke': '#FFFFFF',
                'strokeWidth': 0.8,
              },
              {
                'type': 'polygon',
                'points': [
                  [6, 18],
                  [12, 8],
                  [18, 18],
                ],
                'fill': '#FFD60A',
                'opacity': 0.5,
              },
              {'type': 'circle', 'cx': 12, 'cy': 12, 'r': 3, 'fill': '#FFFFFF'},
              {'type': 'oval', 'cx': 12, 'cy': 16, 'rx': 4, 'ry': 2, 'fill': '#34D399'},
              {'type': 'rect', 'x': 2, 'y': 2, 'w': 4, 'h': 4, 'fill': '#64D2FF'},
              {'type': 'rrect', 'x': 18, 'y': 2, 'w': 4, 'h': 4, 'rx': 1, 'fill': '#BF5AF2'},
              {'type': 'line', 'x1': 0, 'y1': 22, 'x2': 24, 'y2': 22, 'stroke': '#FFD60A', 'strokeWidth': 1.0},
              {'type': 'arc', 'cx': 12, 'cy': 12, 'rx': 9, 'ry': 9, 'startDeg': 0, 'sweepDeg': 120, 'stroke': '#FFFFFF', 'strokeWidth': 0.7},
              {'type': 'text', 'text': '端', 'x': 12, 'y': 12, 'fontSize': 8, 'fill': '#FFFFFF'},
            ],
          },
        },
        {
          'shape': 'sparkle',
          'direction': 'float',
          'colors': ['#FDE68A'],
        },
        {
          'shape': 'leaf',
          'direction': 'left',
          'colors': ['#34D399'],
        },
        {
          'shape': 'petal',
          'direction': 'right',
          'colors': ['#FB7185'],
        },
      ],
      'customCanvas': [
        {
          'x': 0.15,
          'y': 0.2,
          'size': 0.18,
          'brightness': 'all',
          'swayAmp': 10,
          'bobAmp': 6,
          'pulseAmp': 0.08,
          'rotateSpeed': 0.2,
          'baseColor': '#FFD60A',
          'draw': {
            'viewBox': [-1, -1, 2, 2],
            'commands': [
              {
                'type': 'circle',
                'cx': 0,
                'cy': 0,
                'r': 0.9,
                'gradient': {
                  'type': 'radial',
                  'colors': ['#FFD60A', '#00FFD60A'],
                },
              },
              {'type': 'text', 'text': '安康', 'x': 0, 'y': 0, 'fontSize': 0.6, 'fill': '#FFFFFF'},
            ],
          },
        },
      ],
    });
    expect(themeCfg, isNotNull);
    expect(themeCfg!.resolveParticleSpecs(isDark: false).length, 5);
    expect(themeCfg.resolveCustomCanvas().length, 1);

    for (final spec in [
      (size: const Size(390, 844), isDark: false),
      (size: const Size(1280, 720), isDark: true),
    ]) {
      tester.view.physicalSize = spec.size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('custom-${spec.isDark}-${spec.size.width}'),
          theme: spec.isDark
              ? CelstColors.darkTheme(featuredTheme: themeCfg)
              : CelstColors.theme(featuredTheme: themeCfg),
          home: const CelstAmbientBackground(
            animate: true,
            child: Scaffold(
              backgroundColor: Colors.transparent,
              body: Center(child: Text('自定义绘制测试')),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      expect(tester.takeException(), isNull);
      expect(find.byType(CustomPaint), findsWidgets);
    }
  });
}
