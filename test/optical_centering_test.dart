import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/ios/celst_pill_badge.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/ios_tokens.dart';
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
        matching: find.byType(ElevatedButton),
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
}
