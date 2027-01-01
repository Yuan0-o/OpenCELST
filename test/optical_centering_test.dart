import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/ios/celst_grouped_list.dart';
import 'package:opencelst/ui/ios/celst_pill_badge.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/featured_theme.dart';
import 'package:opencelst/ui/theme/ios_tokens.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _EmptyPaperRepository extends PaperRepository {
  @override
  Future<List<OnlinePaperEntry>> fetchOnlineCatalog() async => const [];
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets(
      'CelstOpticalText applies NotoSansSC strut metrics with zero default Y offset',
      (tester) async {
    expect(CelstOpticalText.offsetForFontSize(11), 0.0);
    expect(CelstOpticalText.offsetForFontSize(15), 0.0);
    expect(CelstOpticalText.offsetForFontSize(16), 0.0);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: const Scaffold(
          body: Center(
            child: CelstOpticalText(
              '进入考试',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
          ),
        ),
      ),
    );
    await tester.pump();

    final textWidget = tester.widget<Text>(find.text('进入考试'));
    expect(textWidget.strutStyle, isNotNull);
    expect(textWidget.strutStyle!.fontFamily, IosText.fontFamily);
    expect(textWidget.strutStyle!.height, 1.0);
    expect(
      textWidget.strutStyle!.leadingDistribution,
      TextLeadingDistribution.even,
    );
    expect(textWidget.strutStyle!.forceStrutHeight, isTrue);

    expect(
      find.descendant(
        of: find.byType(CelstOpticalText),
        matching: find.byType(Transform),
      ),
      findsNothing,
    );
  });

  for (final viewport in const [
    (label: 'mobile', size: Size(390, 844)),
    (label: 'desktop', size: Size(1280, 800)),
  ]) {
    testWidgets(
        'HomeScreen 进入考试 button label and icon are vertically centered (${viewport.label})',
        (tester) async {
      tester.view.physicalSize = viewport.size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: HomeScreen(
            keyPool: XfKeyPool(),
            paperRepository: _EmptyPaperRepository(),
            onEnterSoundCheck: (_) {},
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      final labelFinder = find.text('进入考试');
      expect(labelFinder, findsOneWidget);

      final enterBtn = find.ancestor(
        of: labelFinder,
        matching: find.bySubtype<ElevatedButton>(),
      );
      expect(enterBtn, findsOneWidget);

      final btnCenterY = tester.getCenter(enterBtn).dy;
      final labelCenterY = tester.getCenter(labelFinder).dy;
      expect(
        (labelCenterY - btnCenterY).abs(),
        lessThanOrEqualTo(1.0),
      );

      final micIcon = find.descendant(
        of: enterBtn,
        matching: find.byIcon(Icons.mic_none_rounded),
      );
      expect(micIcon, findsOneWidget);
      final micCenterY = tester.getCenter(micIcon).dy;
      expect(
        (labelCenterY - micCenterY).abs(),
        lessThanOrEqualTo(1.0),
      );

      final transforms = tester.widgetList<Transform>(
        find.descendant(
          of: enterBtn,
          matching: find.byType(Transform),
        ),
      );
      for (final transform in transforms) {
        expect(transform.transform.getTranslation().y.abs(), lessThanOrEqualTo(0.001));
      }
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
      'SettingsPage removes browser/advanced subtitles and centers 特色主题•<label>',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: MockClient((_) async => http.Response('{"ok":false}', 401)),
    );
    addTearDown(auth.dispose);

    final themeClient = MockClient((_) async {
      return http.Response(
        jsonEncode({
          'ok': true,
          'theme': {
            ...FeaturedThemeConfig.newYear2027.toJson(),
            'name': '春节限定',
          },
        }),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });
    addTearDown(themeClient.close);

    final tc = ThemeController(
      initialFeaturedTheme: FeaturedThemeConfig.newYear2027,
      httpClient: themeClient,
    );
    addTearDown(tc.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(
          featuredTheme: FeaturedThemeConfig.newYear2027,
        ),
        home: SettingsPage(
          authController: auth,
          themeController: tc,
          isWeb: false,
        ),
      ),
    );
    await tester.pump();

    expect(find.text('打开网页、数据保留与清理'), findsNothing);
    expect(find.text('底层模型、评分占比与自定义接口'), findsNothing);
    expect(find.text('元旦限定主题'), findsNothing);
    expect(find.text('内置浏览器'), findsOneWidget);
    expect(find.text('高级设置'), findsOneWidget);

    final labelFinder = find.text('特色主题•元旦限定');
    expect(labelFinder, findsOneWidget);
    final iconFinder = find.byIcon(Icons.palette_rounded);
    expect(iconFinder, findsOneWidget);

    final labelCenterY = tester.getCenter(labelFinder).dy;
    final iconCenterY = tester.getCenter(iconFinder).dy;
    expect((labelCenterY - iconCenterY).abs(), lessThanOrEqualTo(1.0));

    final featuredRow = find.ancestor(
      of: labelFinder,
      matching: find.byType(CelstGroupedRow),
    );
    expect(featuredRow, findsOneWidget);
    final transforms = tester.widgetList<Transform>(
      find.descendant(
        of: featuredRow,
        matching: find.byType(Transform),
      ),
    );
    for (final transform in transforms) {
      expect(transform.transform.getTranslation().y.abs(), lessThanOrEqualTo(0.001));
    }

    await tc.refreshFeaturedTheme('https://api.opencelst.cv');
    await tester.pump();
    expect(find.text('特色主题•春节限定'), findsOneWidget);
    expect(find.text('特色主题•元旦限定'), findsNothing);
    expect(tester.takeException(), isNull);
  });
}
