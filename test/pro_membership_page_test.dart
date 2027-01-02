import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/ui/ios/ios_ui.dart';
import 'package:opencelst/ui/screens/pro_membership_page.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/ios_tokens.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<AuthController> _buildAuth({
  required Map<String, dynamic> userJson,
  VoidCallback? onRefreshMe,
}) async {
  final mockClient = MockClient((req) async {
    if (req.url.path == '/api/auth/me') {
      onRefreshMe?.call();
      return http.Response(
        jsonEncode({'ok': true, 'user': userJson}),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    }
    return http.Response(
      jsonEncode({'ok': true}),
      200,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  });
  final auth = AuthController(
    apiBaseUrlProvider: () => 'https://api.opencelst.cv',
    client: mockClient,
  );
  addTearDown(auth.dispose);
  await auth.refreshMe();
  return auth;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  tearDown(() {
    CelstToast.hideCurrent();
  });

  for (final spec in const [
    (label: 'dark mobile', isDark: true, size: Size(390, 844)),
    (label: 'light mobile', isDark: false, size: Size(390, 844)),
    (label: 'dark desktop', isDark: true, size: Size(1280, 800)),
    (label: 'light desktop', isDark: false, size: Size(1280, 800)),
  ]) {
    testWidgets(
        'ProMembershipPage permanent Pro renders four-section layout (${spec.label})',
        (tester) async {
      tester.view.physicalSize = spec.size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      var startedPractice = false;
      final auth = await _buildAuth(
        userJson: {
          'user_id': '10000128',
          'username': 'Guardian',
          'avatar_initial': 'G',
          'is_pro': true,
          'pro_permanent': true,
          'pro_status': 'permanent',
          'created_at': 1797336000, // 2026-12-15 12:00:00 UTC -> 2026.12
        },
      );
      final theme = spec.isDark ? CelstColors.darkTheme() : CelstColors.theme();
      final palette = theme.extension<CelstPalette>()!;

      await tester.pumpWidget(
        MaterialApp(
          theme: theme,
          home: ProMembershipPage(
            authController: auth,
            onStartPractice: () => startedPractice = true,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);

      // 1. Transparent navigation bar with neutral back arrow (not red/accent)
      final headerFinder = find.byType(AccountSubpageHeader);
      expect(headerFinder, findsOneWidget);
      expect(
        find.descendant(
          of: headerFinder,
          matching: find.byType(GlassSurface),
        ),
        findsNothing,
      );
      final backIcon = tester.widget<Icon>(
        find.descendant(
          of: headerFinder,
          matching: find.byIcon(Icons.arrow_back_ios_new_rounded),
        ),
      );
      expect(backIcon.color, isNot(palette.red));
      expect(backIcon.color, isNot(IosColors.systemRedDark));
      expect(backIcon.color, isNot(IosColors.systemRedLight));
      expect(
        backIcon.color,
        spec.isDark
            ? Colors.white.withValues(alpha: 0.78)
            : palette.secondaryLabel,
      );

      // 2. Borderless thank-you hero with copy intact (strictly 2 lines, 1 sentence per line)
      expect(find.text('感谢支持 OpenCELST Premium'), findsOneWidget);
      const expectedThankYouCopy =
          '你的每一份支持，都在守护这方安静、纯粹的听说考场长久亮灯。\n愿你备考顺利，从容开口。';
      final thankYouCopyFinder = find.text(expectedThankYouCopy);
      expect(thankYouCopyFinder, findsOneWidget);
      final thankYouPara =
          tester.renderObject<RenderParagraph>(thankYouCopyFinder);
      final thankYouPainter = TextPainter(
        text: thankYouPara.text,
        textDirection: TextDirection.ltr,
        textScaler: thankYouPara.textScaler,
        maxLines: thankYouPara.maxLines,
      )..layout(maxWidth: thankYouPara.size.width + 0.5);
      expect(thankYouPainter.computeLineMetrics().length, 2);
      final thankYouFittedBox = find.ancestor(
        of: thankYouCopyFinder,
        matching: find.byType(FittedBox),
      );
      expect(thankYouFittedBox, findsOneWidget);
      expect(
        tester.getSize(thankYouFittedBox).width,
        lessThanOrEqualTo(spec.size.width - 40 + 0.5),
      );
      expect(
        find.ancestor(
          of: find.text('感谢支持 OpenCELST Premium'),
          matching: find.byType(GlassSurface),
        ),
        findsNothing,
      );

      // 3. Physical membership card (clean details, old redundant copy removed)
      expect(find.text('OpenCELST Premium'), findsWidgets);
      expect(find.text('已激活'), findsOneWidget);
      expect(find.text('长期有效'), findsOneWidget);
      expect(find.text('守护者 #0128'), findsOneWidget);
      expect(find.text('点灯于 2026.12'), findsOneWidget);
      expect(find.text('Premium'), findsNothing);
      expect(find.text('Premium 权益生效中'), findsNothing);
      expect(find.text('全部 48 套真题、AI 模拟卷与每日模考均已解锁。'), findsNothing);

      // 4. Minimalist benefit list with subtitles & unlocked states
      expect(find.text('全部 48 套历年真题与 .zip 导入'), findsOneWidget);
      expect(find.text('完整覆盖近年广东高考听说真题与自定义题包'), findsOneWidget);
      expect(find.text('无限次 AI 模拟卷与专项特训'), findsOneWidget);
      expect(find.text('随时按需生成贴合考纲的模拟卷与分题型练习'), findsOneWidget);
      expect(find.text('每日无限次全真模考与练习'), findsOneWidget);
      expect(find.text('不限次数完整模拟人机对话全流程并保存记录'), findsOneWidget);
      expect(find.text('已解锁'), findsNWidgets(3));

      // 5. Bottom closing CTA & footer link (only contact developer)
      expect(find.text('开始今日模考'), findsOneWidget);
      expect(find.text('联系开发者'), findsOneWidget);
      expect(find.text('永久买断权益'), findsNothing);
      expect(find.text('续费兑换码'), findsNothing);
      expect(find.text('恢复购买'), findsNothing);
      expect(find.text('·'), findsNothing);

      await tester.ensureVisible(find.text('开始今日模考'));
      await tester.tap(find.text('开始今日模考'));
      await tester.pumpAndSettle();
      expect(startedPractice, isTrue);

      // Contact developer opens bottom sheet with support email
      await tester.ensureVisible(find.text('联系开发者'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('联系开发者'));
      await tester.pumpAndSettle();
      expect(find.text('support@opencelst.cv'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('ProMembershipPage timed Pro shows remaining duration and renew actions',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final expiresAt =
        DateTime.now().add(const Duration(days: 45)).millisecondsSinceEpoch ~/
            1000;
    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000042',
        'username': 'TimedPro',
        'avatar_initial': 'T',
        'is_pro': true,
        'pro_permanent': false,
        'pro_expires_at': expiresAt,
        'pro_status': 'active',
        'created_at': 1760000000,
      },
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    expect(find.text('已激活'), findsOneWidget);
    expect(find.textContaining('剩余'), findsOneWidget);
    expect(find.textContaining('有效期至'), findsOneWidget);
    expect(find.text('守护者 #0042'), findsOneWidget);
    expect(find.text('开始今日模考'), findsOneWidget);
    expect(find.text('使用兑换码续费 Premium'), findsOneWidget);
    expect(find.text('联系开发者'), findsOneWidget);
    expect(find.text('续费兑换码'), findsNothing);
    expect(find.text('永久买断权益'), findsNothing);
    expect(find.text('恢复购买'), findsNothing);
    expect(find.text('·'), findsNothing);
    expect(find.text('已解锁'), findsNWidgets(3));

    await tester.drag(find.byType(CustomScrollView), const Offset(0, -300));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('联系开发者'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('联系开发者'));
    await tester.pumpAndSettle();
    expect(find.text('support@opencelst.cv'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('ProMembershipPage non-Pro shows pitch, contacts, and redeem button',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000999',
        'username': 'FreeUser',
        'avatar_initial': 'F',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
      },
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    expect(find.text('12'), findsOneWidget);
    expect(find.textContaining('2027'), findsWidgets);
    expect(find.textContaining('除特别说明外，会员天数可自动叠加'), findsOneWidget);
    expect(find.text('致每一位备考的前行者'), findsOneWidget);
    expect(find.text('祝备考顺利，开口从容。'), findsOneWidget);
    expect(find.text('Evander Y. Zhao & Kevin Lin'), findsOneWidget);
    expect(find.text('OpenCELST 创始人'), findsNothing);
    expect(find.text('support@opencelst.cv'), findsOneWidget);
    expect(find.textContaining('13417147621'), findsOneWidget);
    expect(find.textContaining('13417093336'), findsOneWidget);
    expect(find.text('已解锁'), findsNothing);
    expect(find.text('完整覆盖近年广东高考听说真题与自定义题包'), findsOneWidget);
    expect(
      tester.getRect(find.byKey(const ValueKey('pro-letter-card'))).bottom,
      lessThan(
        tester
            .getRect(
              find.byKey(const ValueKey('pro-plan-card-exam_2027_season')),
            )
            .top,
      ),
    );

    await tester.scrollUntilVisible(find.text('输入兑换码开通 Premium'), 200);
    expect(find.text('输入兑换码开通 Premium'), findsOneWidget);
    expect(find.text('恢复购买'), findsNothing);
    expect(find.byIcon(Icons.info_outline_rounded), findsNothing);
    expect(tester.takeException(), isNull);
  });

  for (final spec in const [
    (label: 'dark', isDark: true),
    (label: 'light', isDark: false),
  ]) {
    testWidgets(
        'ProMembershipPage displays reasonMessage banner for non-Pro (${spec.label})',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final auth = await _buildAuth(
        userJson: {
          'user_id': '10000999',
          'username': 'FreeUser',
          'avatar_initial': 'F',
          'is_pro': false,
          'pro_permanent': false,
          'pro_status': 'free',
          'created_at': 1760000000,
        },
      );
      const reason = '非 Premium 账号每天最多进行 2 次模考，今日次数已用完。';

      await tester.pumpWidget(
        MaterialApp(
          theme: spec.isDark ? CelstColors.darkTheme() : CelstColors.theme(),
          home: ProMembershipPage(
            authController: auth,
            reasonMessage: reason,
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(find.text(reason), findsOneWidget);
      expect(find.byIcon(Icons.info_outline_rounded), findsOneWidget);
    });
  }

  testWidgets(
      'openProMembershipPage returns to previous page on back and reports upgrade status',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final expiresAt =
        DateTime.now().add(const Duration(days: 90)).millisecondsSinceEpoch ~/
            1000;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000999',
              'username': 'FreeUser',
              'email': 'freeuser@example.com',
              'avatar_initial': 'F',
              'is_pro': false,
              'pro_permanent': false,
              'pro_status': 'free',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/pro/redeem') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'duration_days': 90,
            'pro_expires_at': expiresAt,
            'stacked': false,
            'user': {
              'user_id': '10000999',
              'username': 'FreeUser',
              'email': 'freeuser@example.com',
              'avatar_initial': 'F',
              'is_pro': true,
              'pro_permanent': false,
              'pro_expires_at': expiresAt,
              'pro_status': 'active',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(
        jsonEncode({'ok': true}),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    bool? lastResult;
    const reason = '今日免费次数已用完';

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: Builder(
          builder: (ctx) => Scaffold(
            body: Center(
              child: ElevatedButton(
                onPressed: () async {
                  lastResult = await openProMembershipPage(
                    ctx,
                    auth,
                    reasonMessage: reason,
                  );
                },
                child: const Text('Previous Page Trigger'),
              ),
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Open without redeeming, then press back -> returns to previous page with false
    await tester.tap(find.text('Previous Page Trigger'));
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(find.text('开通 OpenCELST Premium'), findsNothing);
    expect(find.text(reason), findsOneWidget);

    await tester.tap(find.byTooltip('返回'));
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Previous Page Trigger'), findsOneWidget);
    expect(lastResult, isFalse);

    // Open again, redeem Pro code, then press back -> returns to previous page with true
    await tester.tap(find.text('Previous Page Trigger'));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(
      find.text('输入兑换码开通 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    expect(find.textContaining('除特殊说明外，会员天数可叠加'), findsOneWidget);
    await tester.enterText(
      find.byType(TextField).first,
      'Premium-TEST-CODE-1234',
    );
    await tester.tap(find.text('立即兑换'));
    await tester.pumpAndSettle();
    expect(find.text('感谢你的支持'), findsOneWidget);
    await tester.tap(find.text('开始练习'));
    await tester.pumpAndSettle();

    await tester.tap(find.byTooltip('返回'));
    await tester.pumpAndSettle();
    expect(find.text('Previous Page Trigger'), findsOneWidget);
    expect(lastResult, isTrue);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage unbound email disables redeem input and shows notice',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000888',
        'username': 'NoEmailUser',
        'avatar_initial': 'N',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
      },
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    await tester.scrollUntilVisible(
      find.text('输入兑换码开通 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();

    expect(find.textContaining('请先在「账号」中绑定邮箱'), findsOneWidget);
    expect(
      tester.widget<TextField>(find.byType(TextField).first).enabled,
      isFalse,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage timed Pro shows stacked copy when renewing with stacked=true',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final oldExp =
        DateTime.now().add(const Duration(days: 30)).millisecondsSinceEpoch ~/
            1000;
    final newExp = oldExp + 7 * 86400;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000777',
              'username': 'StackUser',
              'email': 'stack@example.com',
              'avatar_initial': 'S',
              'is_pro': true,
              'pro_permanent': false,
              'pro_expires_at': oldExp,
              'pro_status': 'active',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.method == 'POST' && req.url.path == '/api/account/pro/redeem') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'duration_days': 7,
            'pro_expires_at': newExp,
            'previous_expires_at': oldExp,
            'stacked': true,
            'user': {
              'user_id': '10000777',
              'username': 'StackUser',
              'email': 'stack@example.com',
              'avatar_initial': 'S',
              'is_pro': true,
              'pro_permanent': false,
              'pro_expires_at': newExp,
              'pro_status': 'active',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    await tester.scrollUntilVisible(
      find.text('使用兑换码续费 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('使用兑换码续费 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('使用兑换码续费 Premium'));
    await tester.pumpAndSettle();

    expect(
      find.textContaining('除特殊说明外，多次兑换或邀请获赠的会员天数自动顺延叠加'),
      findsOneWidget,
    );
    await tester.enterText(
      find.byType(TextField).first,
      'Premium-STACK-CODE-0001',
    );
    await tester.tap(find.text('立即兑换'));
    await tester.pumpAndSettle();

    expect(find.textContaining('Premium 已顺延叠加 7 天'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  for (final spec in const [
    (label: 'dark', isDark: true),
    (label: 'light', isDark: false),
  ]) {
    testWidgets(
        'ProMembershipPage expired Pro shows restore purchase and triggers refreshMe (${spec.label})',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      var refreshCount = 0;
      final pastExp =
          DateTime.now().subtract(const Duration(days: 5)).millisecondsSinceEpoch ~/
              1000;
      final auth = await _buildAuth(
        userJson: {
          'user_id': '10000555',
          'username': 'ExpiredUser',
          'avatar_initial': 'E',
          'is_pro': false,
          'pro_permanent': false,
          'pro_expires_at': pastExp,
          'pro_status': 'expired',
          'created_at': 1760000000,
        },
        onRefreshMe: () => refreshCount++,
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: spec.isDark ? CelstColors.darkTheme() : CelstColors.theme(),
          home: ProMembershipPage(authController: auth),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);

      expect(find.text('原权益已到期，欢迎继续同行'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.text('恢复购买'),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      await tester.ensureVisible(find.text('恢复购买'));
      await tester.pumpAndSettle();
      expect(find.text('恢复购买'), findsOneWidget);

      final beforeRefresh = refreshCount;
      await tester.tap(find.text('恢复购买'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      expect(refreshCount, beforeRefresh + 1);
      expect(find.text('已同步最新 Premium 权益状态'), findsOneWidget);
      await tester.pump(const Duration(seconds: 4));
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
      'ProMembershipPage expired Pro transitions to active view and hides restore purchase after sync',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final pastExp =
        DateTime.now().subtract(const Duration(days: 5)).millisecondsSinceEpoch ~/
            1000;
    final futureExp =
        DateTime.now().add(const Duration(days: 60)).millisecondsSinceEpoch ~/
            1000;
    var meCalls = 0;
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        meCalls++;
        final active = meCalls >= 2;
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000556',
              'username': 'RenewedUser',
              'avatar_initial': 'R',
              'is_pro': active,
              'pro_permanent': false,
              'pro_expires_at': active ? futureExp : pastExp,
              'pro_status': active ? 'active' : 'expired',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(
        jsonEncode({'ok': true}),
        200,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    await tester.scrollUntilVisible(
      find.text('恢复购买'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('恢复购买'));
    await tester.pumpAndSettle();
    expect(find.text('恢复购买'), findsOneWidget);

    await tester.tap(find.text('恢复购买'));
    await tester.pumpAndSettle();
    expect(find.text('已激活'), findsOneWidget);
    expect(find.text('恢复购买'), findsNothing);
    await tester.pump(const Duration(seconds: 4));
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage falls back to past pro_expires_at when pro_status is omitted',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final pastExp =
        DateTime.now().subtract(const Duration(days: 2)).millisecondsSinceEpoch ~/
            1000;
    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000557',
        'username': 'FallbackExpired',
        'avatar_initial': 'F',
        'is_pro': false,
        'pro_permanent': false,
        'pro_expires_at': pastExp,
        'created_at': 1760000000,
      },
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('原权益已到期，欢迎继续同行'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('恢复购买'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('恢复购买'));
    await tester.pumpAndSettle();
    expect(find.text('恢复购买'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'openProMembershipPage deduplicates concurrent pushes on the same Navigator',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000801',
        'username': 'ActivePro',
        'avatar_initial': 'A',
        'is_pro': true,
        'pro_permanent': true,
        'pro_status': 'permanent',
        'created_at': 1760000000,
      },
    );

    late BuildContext rootCtx;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: Builder(
          builder: (ctx) {
            rootCtx = ctx;
            return const Scaffold(body: Center(child: Text('Root Screen')));
          },
        ),
      ),
    );
    await tester.pumpAndSettle();

    final first = openProMembershipPage(rootCtx, auth);
    final second = openProMembershipPage(rootCtx, auth);
    await tester.pumpAndSettle();

    expect(find.byType(ProMembershipPage), findsOneWidget);
    expect(await second, isFalse);

    await tester.tap(find.byTooltip('返回'));
    await tester.pumpAndSettle();
    expect(await first, isFalse);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Root Screen'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage ignores rapid double-taps on start practice and back buttons',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000802',
        'username': 'ActivePro',
        'avatar_initial': 'A',
        'is_pro': true,
        'pro_permanent': true,
        'pro_status': 'permanent',
        'created_at': 1760000000,
      },
    );

    final navKey = GlobalKey<NavigatorState>();
    var startCount = 0;

    await tester.pumpWidget(
      MaterialApp(
        navigatorKey: navKey,
        theme: CelstColors.darkTheme(),
        home: const Scaffold(body: Center(child: Text('Base Screen'))),
      ),
    );
    await tester.pumpAndSettle();

    navKey.currentState!.push(
      CelstPageRoute<void>(
        builder: (_) => const Scaffold(
          body: Center(child: Text('Underlying Screen')),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Underlying Screen'), findsOneWidget);

    pushProMembershipPage(
      navKey.currentState!,
      auth,
      onStartPractice: () => startCount++,
    );
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsOneWidget);

    await tester.ensureVisible(find.text('开始今日模考'));
    await tester.pumpAndSettle();
    final startCenter = tester.getCenter(find.text('开始今日模考'));
    await tester.tapAt(startCenter);
    await tester.tapAt(startCenter);
    await tester.pumpAndSettle();

    expect(startCount, 1);
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Underlying Screen'), findsOneWidget);

    pushProMembershipPage(
      navKey.currentState!,
      auth,
      onStartPractice: () => startCount++,
    );
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsOneWidget);

    final backCenter = tester.getCenter(find.byTooltip('返回'));
    await tester.tapAt(backCenter);
    await tester.tapAt(backCenter);
    await tester.pumpAndSettle();

    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Underlying Screen'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'Web browser pop exits ProMembershipPage immediately without a second reverse transition',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    CelstPageTransitionCoordinator.debugForceWebOverride = true;
    addTearDown(CelstPageTransitionCoordinator.resetForTest);

    final auth = await _buildAuth(
      userJson: {
        'user_id': '10000803',
        'username': 'WebPro',
        'avatar_initial': 'W',
        'is_pro': true,
        'pro_permanent': true,
        'pro_status': 'permanent',
        'created_at': 1760000000,
      },
    );

    late BuildContext rootCtx;
    await tester.pumpWidget(
      CelstWebPopRouteObserver(
        child: MaterialApp(
          theme: CelstColors.darkTheme(),
          home: Builder(
            builder: (ctx) {
              rootCtx = ctx;
              return const Scaffold(body: Center(child: Text('Root Screen')));
            },
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    openProMembershipPage(rootCtx, auth);
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsOneWidget);

    final handled = await tester.binding.handlePopRoute();
    expect(handled, isTrue);
    await tester.pump();
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Root Screen'), findsOneWidget);
    expect(CelstPageTransitionCoordinator.isBrowserPopPending, isFalse);

    // Subsequent in-app back button pop still works with its normal transition.
    openProMembershipPage(rootCtx, auth);
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsOneWidget);

    await tester.tap(find.byTooltip('返回'));
    await tester.pump(const Duration(milliseconds: 16));
    expect(find.byType(ProMembershipPage), findsOneWidget);
    await tester.pumpAndSettle();
    expect(find.byType(ProMembershipPage), findsNothing);
    expect(find.text('Root Screen'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'CelstWebPopRouteObserver respects PopScope and clears pending flag after frame',
      (tester) async {
    CelstPageTransitionCoordinator.debugForceWebOverride = true;
    addTearDown(CelstPageTransitionCoordinator.resetForTest);

    var popBlocked = false;
    await tester.pumpWidget(
      CelstWebPopRouteObserver(
        child: MaterialApp(
          theme: CelstColors.darkTheme(),
          home: PopScope<Object?>(
            canPop: false,
            onPopInvokedWithResult: (didPop, _) {
              if (!didPop) popBlocked = true;
            },
            child: const Scaffold(body: Center(child: Text('Blocked Screen'))),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    final handled = await tester.binding.handlePopRoute();
    expect(handled, isTrue);
    expect(popBlocked, isTrue);
    expect(find.text('Blocked Screen'), findsOneWidget);
    expect(CelstPageTransitionCoordinator.isBrowserPopPending, isTrue);

    await tester.pump();
    expect(CelstPageTransitionCoordinator.isBrowserPopPending, isFalse);
    expect(find.text('Blocked Screen'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage reflects live single-plan override from /api/pro/plans in page and redeem dialog',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000901',
              'username': 'LiveSingle',
              'email': 'single@example.com',
              'avatar_initial': 'L',
              'is_pro': false,
              'pro_permanent': false,
              'pro_status': 'free',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.url.path == '/api/pro/plans') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'config': {
              'version': 5,
              'headline': 'OpenCELST Premium',
              'expired_subtitle': '原权益已到期，欢迎继续同行',
              'letter_title': '春季方案更新',
              'letter_paragraphs': ['全新单季权益已上线。'],
              'letter_signature': 'OpenCELST 团队',
              'letter_role': '开发者',
              'redeem_notice': '当前方案：¥29 / 90 天有效期（除特殊说明外，会员天数可叠加）',
              'plans': [
                {
                  'id': 'spring_90',
                  'name': '春季季卡',
                  'currency': '¥',
                  'price': '29',
                  'original_price': '45',
                  'validity_label': '90 天有效期',
                  'duration_days': 90,
                  'billing_cycle': 'quarterly',
                  'badge': '限时',
                  'description': '可叠加',
                  'recommended': true,
                  'enabled': true,
                  'sort_order': 0,
                },
              ],
              'benefits': [
                {
                  'icon': 'sparkles',
                  'title': 'AI 模拟卷畅练',
                  'subtitle': '随时生成贴合考纲的新题',
                },
              ],
              'contacts': [
                {
                  'icon': 'email',
                  'title': '邮箱联系',
                  'subtitle': 'vip@opencelst.cv',
                  'copy_label': '邮箱',
                  'copy_value': 'vip@opencelst.cv',
                },
              ],
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('29'), findsOneWidget);
    expect(find.text('¥45'), findsOneWidget);
    expect(find.text('90 天有效期'), findsOneWidget);
    expect(find.text('限时'), findsOneWidget);
    expect(find.text('AI 模拟卷畅练'), findsOneWidget);
    expect(find.text('vip@opencelst.cv'), findsOneWidget);

    await tester.scrollUntilVisible(
      find.text('输入兑换码开通 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();

    expect(
      find.descendant(
        of: find.byType(CelstAlertDialog),
        matching: find.textContaining('¥29 / 90 天有效期'),
      ),
      findsOneWidget,
    );
    expect(
      find.descendant(
        of: find.byType(CelstAlertDialog),
        matching: find.textContaining('vip@opencelst.cv'),
      ),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  for (final spec in const [
    (label: 'dark mobile', isDark: true, size: Size(390, 844)),
    (label: 'light mobile', isDark: false, size: Size(390, 844)),
    (label: 'dark desktop', isDark: true, size: Size(1280, 800)),
    (label: 'light desktop', isDark: false, size: Size(1280, 800)),
  ]) {
    testWidgets(
        'ProMembershipPage renders multiple monthly/yearly plans without selection UI (${spec.label})',
        (tester) async {
      tester.view.physicalSize = spec.size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final mockClient = MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '10000902',
                'username': 'MultiPlanUser',
                'email': 'multi@example.com',
                'avatar_initial': 'M',
                'is_pro': false,
                'pro_permanent': false,
                'pro_status': 'free',
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/pro/plans') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'config': {
                'version': 6,
                'headline': 'OpenCELST Premium',
                'expired_subtitle': '原权益已到期，欢迎继续同行',
                'letter_title': '',
                'letter_paragraphs': [],
                'letter_signature': '',
                'letter_role': '',
                'redeem_notice': '',
                'plans': [
                  {
                    'id': 'monthly',
                    'name': '月度会员',
                    'currency': '¥',
                    'price': '15',
                    'original_price': '',
                    'validity_label': '30 天有效期',
                    'duration_days': 30,
                    'billing_cycle': 'monthly',
                    'badge': '',
                    'description': '按月灵活开通',
                    'recommended': false,
                    'enabled': true,
                    'sort_order': 0,
                  },
                  {
                    'id': 'yearly',
                    'name': '年度会员',
                    'currency': '¥',
                    'price': '98',
                    'original_price': '180',
                    'validity_label': '365 天有效期',
                    'duration_days': 365,
                    'billing_cycle': 'yearly',
                    'badge': '最划算',
                    'description': '全年畅练',
                    'recommended': true,
                    'enabled': true,
                    'sort_order': 1,
                  },
                ],
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(jsonEncode({'ok': true}), 200);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: mockClient,
      );
      addTearDown(auth.dispose);
      await auth.refreshMe();

      await tester.pumpWidget(
        MaterialApp(
          theme: spec.isDark ? CelstColors.darkTheme() : CelstColors.theme(),
          home: ProMembershipPage(authController: auth),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);

      expect(find.byKey(const ValueKey('pro-plan-card-monthly')), findsOneWidget);
      expect(find.byKey(const ValueKey('pro-plan-card-yearly')), findsOneWidget);
      expect(find.text('当前会员方案'), findsOneWidget);
      expect(find.text('月度会员'), findsOneWidget);
      expect(find.text('年度会员'), findsOneWidget);
      expect(find.text('15'), findsOneWidget);
      expect(find.text('98'), findsOneWidget);
      expect(find.text('¥180'), findsOneWidget);
      expect(find.text('最划算'), findsOneWidget);
      expect(find.byKey(const ValueKey('pro-plan-radio-monthly')), findsNothing);
      expect(find.byKey(const ValueKey('pro-plan-radio-yearly')), findsNothing);
      // Display-only: every plan card carries the gold gradient, not just
      // the recommended one.
      for (final id in ['monthly', 'yearly']) {
        final card = tester.widget<DecoratedBox>(
          find.byKey(ValueKey('pro-plan-card-$id')),
        );
        expect(
          (card.decoration as ShapeDecoration).gradient,
          isNotNull,
          reason: 'display-only $id card should be gold',
        );
      }
      expect(find.textContaining('选择'), findsNothing);
      expect(find.byIcon(Icons.check_rounded), findsNothing);

      // Tapping a display-only card has no selection effect
      await tester.ensureVisible(
        find.byKey(const ValueKey('pro-plan-card-monthly')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('pro-plan-card-monthly')));
      await tester.pumpAndSettle();

      await tester.scrollUntilVisible(
        find.text('输入兑换码开通 Premium'),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('输入兑换码开通 Premium'));
      await tester.pumpAndSettle();

      expect(
        find.descendant(
          of: find.byType(CelstAlertDialog),
          matching: find.textContaining('月度会员 ¥15 / 30 天有效期 · 年度会员 ¥98 / 365 天有效期'),
        ),
        findsOneWidget,
      );
      expect(find.textContaining('当前选择'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
      'ProMembershipPage renders selectable monthly/yearly plans when selection_mode=selectable',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000903',
              'username': 'SelectRedeem',
              'email': 'selredeem@example.com',
              'avatar_initial': 'S',
              'is_pro': false,
              'pro_permanent': false,
              'pro_status': 'free',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.url.path == '/api/pro/plans') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'config': {
              'version': 7,
              'headline': 'OpenCELST Premium',
              'expired_subtitle': '原权益已到期，欢迎继续同行',
              'letter_title': '',
              'letter_paragraphs': [],
              'letter_signature': '',
              'letter_role': '',
              'redeem_notice': '',
              'selection_mode': 'selectable',
              'selection_action': 'redeem',
              'plans': [
                {
                  'id': 'monthly',
                  'name': '月度会员',
                  'currency': '¥',
                  'price': '15',
                  'validity_label': '30 天有效期',
                  'duration_days': 30,
                  'billing_cycle': 'monthly',
                  'recommended': false,
                  'enabled': true,
                  'sort_order': 0,
                },
                {
                  'id': 'yearly',
                  'name': '年度会员',
                  'currency': '¥',
                  'price': '98',
                  'original_price': '180',
                  'validity_label': '365 天有效期',
                  'duration_days': 365,
                  'billing_cycle': 'yearly',
                  'badge': '最划算',
                  'recommended': true,
                  'enabled': true,
                  'sort_order': 1,
                },
              ],
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('选择适合你的会员方案'), findsOneWidget);
    expect(find.byKey(const ValueKey('pro-plan-radio-monthly')), findsOneWidget);
    expect(find.byKey(const ValueKey('pro-plan-radio-yearly')), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('pro-plan-card-monthly')));
    await tester.pumpAndSettle();

    // Selectable: only the selected card is gold; the other stays plain.
    ShapeDecoration cardDecoration(String id) {
      final boxes = tester.widgetList<DecoratedBox>(
        find.descendant(
          of: find.byKey(ValueKey('pro-plan-card-$id')),
          matching: find.byType(DecoratedBox),
        ),
      );
      return boxes.first.decoration as ShapeDecoration;
    }

    expect(cardDecoration('monthly').gradient, isNotNull);
    expect(cardDecoration('yearly').gradient, isNull);

    await tester.scrollUntilVisible(
      find.text('输入兑换码开通 Premium'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('输入兑换码开通 Premium'));
    await tester.pumpAndSettle();

    expect(
      find.descendant(
        of: find.byType(CelstAlertDialog),
        matching: find.textContaining('当前选择：月度会员 ¥15 / 30 天有效期'),
      ),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage selectable contact action opens contact sheet with selected plan and keeps redeem fallback',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000904',
              'username': 'SelectContact',
              'email': 'selcontact@example.com',
              'avatar_initial': 'C',
              'is_pro': false,
              'pro_permanent': false,
              'pro_status': 'free',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.url.path == '/api/pro/plans') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'config': {
              'version': 8,
              'headline': 'OpenCELST Premium',
              'expired_subtitle': '原权益已到期，欢迎继续同行',
              'letter_title': '',
              'letter_paragraphs': [],
              'letter_signature': '',
              'letter_role': '',
              'redeem_notice': '',
              'selection_mode': 'selectable',
              'selection_action': 'contact',
              'plans': [
                {
                  'id': 'monthly',
                  'name': '月度会员',
                  'currency': '¥',
                  'price': '15',
                  'validity_label': '30 天有效期',
                  'duration_days': 30,
                  'billing_cycle': 'monthly',
                  'recommended': false,
                  'enabled': true,
                  'sort_order': 0,
                },
                {
                  'id': 'yearly',
                  'name': '年度会员',
                  'currency': '¥',
                  'price': '98',
                  'validity_label': '365 天有效期',
                  'duration_days': 365,
                  'billing_cycle': 'yearly',
                  'recommended': true,
                  'enabled': true,
                  'sort_order': 1,
                },
              ],
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(authController: auth),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('联系开通 年度会员'), findsOneWidget);
    expect(find.text('输入兑换码开通 Premium'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('pro-plan-card-monthly')));
    await tester.pumpAndSettle();
    expect(find.text('联系开通 月度会员'), findsOneWidget);

    await tester.scrollUntilVisible(
      find.text('联系开通 月度会员'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('联系开通 月度会员'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('联系开通 月度会员'));
    await tester.pumpAndSettle();

    expect(find.text('联系开发者'), findsOneWidget);
    expect(find.text('月度会员 · ¥15'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'ProMembershipPage selectable url action opens selected plan url and keeps redeem fallback',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final openedUrls = <String>[];
    final mockClient = MockClient((req) async {
      if (req.url.path == '/api/auth/me') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'user': {
              'user_id': '10000905',
              'username': 'SelectUrl',
              'email': 'selurl@example.com',
              'avatar_initial': 'U',
              'is_pro': false,
              'pro_permanent': false,
              'pro_status': 'free',
              'created_at': 1760000000,
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      if (req.url.path == '/api/pro/plans') {
        return http.Response(
          jsonEncode({
            'ok': true,
            'config': {
              'version': 9,
              'headline': 'OpenCELST Premium',
              'expired_subtitle': '原权益已到期，欢迎继续同行',
              'letter_title': '',
              'letter_paragraphs': [],
              'letter_signature': '',
              'letter_role': '',
              'redeem_notice': '',
              'selection_mode': 'selectable',
              'selection_action': 'url',
              'selection_action_url': 'https://pay.opencelst.cv/default',
              'plans': [
                {
                  'id': 'monthly',
                  'name': '月度会员',
                  'currency': '¥',
                  'price': '15',
                  'validity_label': '30 天有效期',
                  'duration_days': 30,
                  'billing_cycle': 'monthly',
                  'action_url': 'https://pay.opencelst.cv/monthly',
                  'recommended': false,
                  'enabled': true,
                  'sort_order': 0,
                },
                {
                  'id': 'yearly',
                  'name': '年度会员',
                  'currency': '¥',
                  'price': '98',
                  'validity_label': '365 天有效期',
                  'duration_days': 365,
                  'billing_cycle': 'yearly',
                  'action_url': '',
                  'recommended': true,
                  'enabled': true,
                  'sort_order': 1,
                },
              ],
            },
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      }
      return http.Response(jsonEncode({'ok': true}), 200);
    });
    final auth = AuthController(
      apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      client: mockClient,
    );
    addTearDown(auth.dispose);
    await auth.refreshMe();

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.darkTheme(),
        home: ProMembershipPage(
          authController: auth,
          onOpenExternalUrl: (url) async {
            openedUrls.add(url);
            return true;
          },
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('前往开通 年度会员'), findsOneWidget);
    expect(find.text('输入兑换码开通 Premium'), findsOneWidget);

    await tester.scrollUntilVisible(
      find.text('前往开通 年度会员'),
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(find.text('前往开通 年度会员'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('前往开通 年度会员'));
    await tester.pumpAndSettle();
    expect(openedUrls, ['https://pay.opencelst.cv/default']);

    await tester.ensureVisible(
      find.byKey(const ValueKey('pro-plan-card-monthly')),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('pro-plan-card-monthly')));
    await tester.pumpAndSettle();
    expect(find.text('前往开通 月度会员'), findsOneWidget);

    await tester.ensureVisible(find.text('前往开通 月度会员'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('前往开通 月度会员'));
    await tester.pumpAndSettle();
    expect(openedUrls, [
      'https://pay.opencelst.cv/default',
      'https://pay.opencelst.cv/monthly',
    ]);
    expect(tester.takeException(), isNull);
  });

  for (final spec in const [
    (
      label: 'display_only',
      selectionMode: 'display_only',
      subtitle: '当前会员方案',
    ),
    (
      label: 'selectable',
      selectionMode: 'selectable',
      subtitle: '选择适合你的会员方案',
    ),
  ]) {
    testWidgets(
        'ProMembershipPage renders founder letter card above multi-plan cards (${spec.label})',
        (tester) async {
      tester.view.physicalSize = const Size(390, 1000);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final mockClient = MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '10000906',
                'username': 'LetterOrderUser',
                'email': 'letter@example.com',
                'avatar_initial': 'L',
                'is_pro': false,
                'pro_permanent': false,
                'pro_status': 'free',
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/pro/plans') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'config': {
                'version': 10,
                'headline': 'OpenCELST Premium',
                'expired_subtitle': '原权益已到期，欢迎继续同行',
                'letter_title': '致每一位备考的前行者',
                'letter_paragraphs': [
                  '做 OpenCELST，是出于一个简单的想法。',
                  '祝备考顺利，开口从容。',
                ],
                'letter_signature': 'Evander Y. Zhao & Kevin Lin',
                'letter_role': '',
                'redeem_notice': '',
                'selection_mode': spec.selectionMode,
                'selection_action': 'redeem',
                'plans': [
                  {
                    'id': 'monthly',
                    'name': '月度会员',
                    'currency': '¥',
                    'price': '15',
                    'validity_label': '30 天有效期',
                    'duration_days': 30,
                    'billing_cycle': 'monthly',
                    'recommended': false,
                    'enabled': true,
                    'sort_order': 0,
                  },
                  {
                    'id': 'yearly',
                    'name': '年度会员',
                    'currency': '¥',
                    'price': '98',
                    'original_price': '180',
                    'validity_label': '365 天有效期',
                    'duration_days': 365,
                    'billing_cycle': 'yearly',
                    'badge': '最划算',
                    'recommended': true,
                    'enabled': true,
                    'sort_order': 1,
                  },
                ],
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(jsonEncode({'ok': true}), 200);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: mockClient,
      );
      addTearDown(auth.dispose);
      await auth.refreshMe();

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.darkTheme(),
          home: ProMembershipPage(authController: auth),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('致每一位备考的前行者'), findsOneWidget);
      expect(find.byKey(const ValueKey('pro-letter-card')), findsOneWidget);

      final letterRect =
          tester.getRect(find.byKey(const ValueKey('pro-letter-card')));
      final subtitleRect = tester.getRect(find.text(spec.subtitle));
      final monthlyRect =
          tester.getRect(find.byKey(const ValueKey('pro-plan-card-monthly')));
      final yearlyRect =
          tester.getRect(find.byKey(const ValueKey('pro-plan-card-yearly')));

      expect(letterRect.bottom, lessThan(subtitleRect.top));
      expect(letterRect.bottom, lessThan(monthlyRect.top));
      expect(monthlyRect.bottom, lessThan(yearlyRect.top));

      if (spec.selectionMode == 'selectable') {
        await tester.ensureVisible(
          find.byKey(const ValueKey('pro-plan-card-monthly')),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('pro-plan-card-monthly')));
        await tester.pumpAndSettle();
        await tester.scrollUntilVisible(
          find.text('输入兑换码开通 Premium'),
          200,
          scrollable: find.byType(Scrollable).last,
        );
        await tester.ensureVisible(find.text('输入兑换码开通 Premium'));
        await tester.pumpAndSettle();
        await tester.tap(find.text('输入兑换码开通 Premium'));
        await tester.pumpAndSettle();
        expect(
          find.descendant(
            of: find.byType(CelstAlertDialog),
            matching: find.textContaining('当前选择：月度会员 ¥15 / 30 天有效期'),
          ),
          findsOneWidget,
        );
      }

      expect(tester.takeException(), isNull);
    });
  }
}
