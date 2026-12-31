import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/ui/screens/welcome_onboarding_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

void main() {
  testWidgets(
      'welcome onboarding shows 6 pages and user agreement without leaking risk internals',
      (tester) async {
    tester.view.physicalSize = const Size(430, 932);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    for (final spec in <(String name, ThemeData theme)>[
      ('light', CelstColors.theme()),
      ('dark', CelstColors.darkTheme()),
    ]) {
      var continued = false;
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey('onboarding-${spec.$1}'),
          theme: spec.$2,
          home: MediaQuery(
            data: const MediaQueryData(disableAnimations: true),
            child: WelcomeOnboardingScreen(
              username: 'TestUser',
              onContinue: () => continued = true,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Page 1 -> Page 5
      expect(find.text('1 / 6'), findsOneWidget);
      for (var expectedPage = 2; expectedPage <= 6; expectedPage++) {
        await tester.tap(find.text('向右滑动继续阅读'));
        await tester.pumpAndSettle();
        expect(find.text('$expectedPage / 6'), findsOneWidget);
        if (expectedPage == 5) {
          expect(find.text('好友邀请'), findsOneWidget);
          expect(find.text('已知晓，进入首页'), findsNothing);
        }
      }

      // Page 6: User Agreement
      expect(find.text('用户协议'), findsOneWidget);
      expect(find.textContaining('一人一号'), findsOneWidget);
      expect(find.textContaining('禁止逆向'), findsOneWidget);
      expect(find.textContaining('禁止攻击'), findsOneWidget);
      expect(find.text('同意协议，进入首页'), findsOneWidget);

      // Must NOT leak risk-control thresholds or internals
      for (final forbidden in const [
        '白名单',
        '黑名单',
        '风控',
        '4 个',
        '4 台',
        '7 个',
        '8 个',
      ]) {
        expect(
          find.textContaining(forbidden),
          findsNothing,
          reason: '${spec.$1} leaked "$forbidden" on user agreement page',
        );
      }

      await tester.ensureVisible(find.text('同意协议，进入首页'));
      await tester.tap(find.text('同意协议，进入首页'));
      await tester.pumpAndSettle();

      expect(continued, isTrue, reason: '${spec.$1} onContinue not called');
      expect(tester.takeException(), isNull, reason: '${spec.$1} exception');
    }
  });
}
