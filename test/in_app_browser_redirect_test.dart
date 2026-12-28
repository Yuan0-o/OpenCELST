import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/navigation/online_assessment_router.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/in_app_browser_screen.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';

void main() {
  setUp(() {
    OnlineAssessmentRouter.instance.reset();
  });

  group('isOnlineAssessmentUrl', () {
    test('matches online assessment app and legacy redirect hosts', () {
      const positives = [
        'https://app.opencelst.cv',
        'https://app.opencelst.cv/',
        'https://app.opencelst.cv/index.html',
        'https://app.opencelst.cv/login',
        'https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2F',
        'https://app.opencelst.cv/signup',
        'https://app.opencelst.cv/issue',
        'https://app.opencelst.cv/issue?ticket=OC-1234',
        'https://APP.OPENCELST.CV/?tab=home',
        'http://app.opencelst.cv/',
        'https://login.opencelst.cv/',
        'https://signup.opencelst.cv/',
        'https://issue.opencelst.cv/?ticket=OC-99',
      ];
      for (final url in positives) {
        expect(isOnlineAssessmentUrl(url), isTrue, reason: 'should match $url');
      }
    });

    test('excludes marketing site, static assets, non-http, and spoofed hosts',
        () {
      const negatives = [
        'https://opencelst.cv',
        'https://opencelst.cv/download',
        'https://opencelst.cv/changelog',
        'https://opencelst.cv/license',
        'https://api.opencelst.cv/health',
        'https://app.opencelst.cv/media/papers/2026-A/partA.mp4',
        'https://app.opencelst.cv/papers/index.json',
        'https://app.opencelst.cv/assets/brand/logo.png',
        'https://app.opencelst.cv/fonts/fallback/NotoSansSC.otf',
        'https://app.opencelst.cv/canvaskit/canvaskit.wasm',
        'https://app.opencelst.cv/icons/Icon-192.png',
        'https://app.opencelst.cv/main.dart.js',
        'https://app.opencelst.cv/version.json',
        'https://app.opencelst.cv/manifest.json',
        'https://app.opencelst.cv/bundle.zip',
        'https://fakeapp.opencelst.cv/',
        'https://app.opencelst.cv.evil.example/',
        'mailto:support@opencelst.cv',
        'javascript:alert(1)',
        '',
      ];
      for (final url in negatives) {
        expect(
          isOnlineAssessmentUrl(url),
          isFalse,
          reason: 'should NOT match $url',
        );
      }
    });
  });

  group('resolveOnlineAssessmentDestination', () {
    test('unwraps login/signup next parameter for home and issue', () {
      final home = resolveOnlineAssessmentDestination(
        'https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2F',
      );
      expect(home.target, OnlineAssessmentTarget.home);
      expect(home.ticket, isNull);

      final issueFromLogin = resolveOnlineAssessmentDestination(
        'https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2Fissue%3Fticket%3DOC-42',
      );
      expect(issueFromLogin.target, OnlineAssessmentTarget.issue);
      expect(issueFromLogin.ticket, 'OC-42');

      final issueLegacy = resolveOnlineAssessmentDestination(
        'https://issue.opencelst.cv/?ticket=OC-LEGACY',
      );
      expect(issueLegacy.target, OnlineAssessmentTarget.issue);
      expect(issueLegacy.ticket, 'OC-LEGACY');

      final issueTab = resolveOnlineAssessmentDestination(
        'https://app.opencelst.cv/?tab=issue&ticket=OC-TAB',
      );
      expect(issueTab.target, OnlineAssessmentTarget.issue);
      expect(issueTab.ticket, 'OC-TAB');
    });
  });

  testWidgets('openInAppBrowser pops to root without pushing browser screen',
      (tester) async {
    final beforeSeq = OnlineAssessmentRouter.instance.seq;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (rootCtx) => ElevatedButton(
              onPressed: () {
                Navigator.of(rootCtx).push(
                  MaterialPageRoute<void>(
                    builder: (subCtx) => Scaffold(
                      body: ElevatedButton(
                        onPressed: () =>
                            openInAppBrowser(subCtx, 'https://app.opencelst.cv'),
                        child: const Text('open-online'),
                      ),
                    ),
                  ),
                );
              },
              child: const Text('go-sub'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('go-sub'));
    await tester.pumpAndSettle();
    expect(find.text('open-online'), findsOneWidget);

    await tester.tap(find.text('open-online'));
    await tester.pumpAndSettle();

    expect(find.byType(InAppBrowserScreen), findsNothing);
    expect(find.text('go-sub'), findsOneWidget);
    expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
    expect(
      OnlineAssessmentRouter.instance.lastEvent?.target,
      OnlineAssessmentTarget.home,
    );
    expect(find.text('已返回应用内测评'), findsOneWidget);
  });

  testWidgets(
      'direct InAppBrowserScreen with app.opencelst.cv login URL jumps back to root',
      (tester) async {
    final beforeSeq = OnlineAssessmentRouter.instance.seq;
    String? callbackUrl;

    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () {
                Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl:
                          'https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2F',
                      onReturnToApp: (u) => callbackUrl = u,
                    ),
                  ),
                );
              },
              child: const Text('push-browser'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('push-browser'));
    await tester.pump();
    await tester.pumpAndSettle();

    expect(find.byType(InAppBrowserScreen), findsNothing);
    expect(find.text('push-browser'), findsOneWidget);
    expect(callbackUrl, isNotNull);
    expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
  });

  testWidgets(
      'reader mode stays on opencelst.cv subpages and jumps back for app.opencelst.cv links',
      (tester) async {
    final requestedUrls = <String>[];
    final mockClient = MockClient((req) async {
      requestedUrls.add(req.url.toString());
      if (req.url.path == '/download') {
        return http.Response.bytes(
          utf8.encode(
            '<html><head><title>下载页</title></head>'
            '<body><h1>下载 OpenCELST</h1>'
            '<a href="https://app.opencelst.cv">在线测评</a></body></html>',
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: req,
        );
      }
      return http.Response.bytes(
        utf8.encode(
          '<html><head><title>官网</title></head>'
          '<body><h1>OpenCELST</h1>'
          '<a href="https://opencelst.cv/download">下载</a></body></html>',
        ),
        200,
        headers: const {'content-type': 'text/html; charset=utf-8'},
        request: req,
      );
    });

    final beforeSeq = OnlineAssessmentRouter.instance.seq;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () {
                Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl: 'https://opencelst.cv',
                      useWebViewOverride: false,
                      httpClient: mockClient,
                    ),
                  ),
                );
              },
              child: const Text('root-home'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('root-home'));
    await tester.pumpAndSettle();
    expect(find.byType(InAppBrowserScreen), findsOneWidget);
    expect(find.text('下载'), findsOneWidget);

    await tester.tap(find.text('下载'));
    await tester.pumpAndSettle();
    expect(find.byType(InAppBrowserScreen), findsOneWidget);
    expect(find.text('在线测评'), findsOneWidget);

    await tester.tap(find.text('在线测评'));
    await tester.pumpAndSettle();
    expect(find.byType(InAppBrowserScreen), findsNothing);
    expect(find.text('root-home'), findsOneWidget);
    expect(
      requestedUrls.any((u) => u.contains('app.opencelst.cv')),
      isFalse,
    );
    expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
  });

  testWidgets('reader mode intercepts meta refresh redirect to app.opencelst.cv',
      (tester) async {
    final mockClient = MockClient((req) async {
      if (req.url.path == '/go') {
        return http.Response.bytes(
          utf8.encode(
            '<html><head>'
            '<meta http-equiv="refresh" content="0;url=https://app.opencelst.cv/">'
            '</head><body>Redirecting...</body></html>',
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: req,
        );
      }
      return http.Response.bytes(
        utf8.encode(
          '<html><head><title>入口</title></head>'
          '<body><a href="https://opencelst.cv/go">跳转到测评</a></body></html>',
        ),
        200,
        headers: const {'content-type': 'text/html; charset=utf-8'},
        request: req,
      );
    });

    final beforeSeq = OnlineAssessmentRouter.instance.seq;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () {
                Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl: 'https://opencelst.cv',
                      useWebViewOverride: false,
                      httpClient: mockClient,
                    ),
                  ),
                );
              },
              child: const Text('root-meta'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('root-meta'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('跳转到测评'));
    await tester.pumpAndSettle();

    expect(find.byType(InAppBrowserScreen), findsNothing);
    expect(find.text('root-meta'), findsOneWidget);
    expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
  });

  testWidgets('reader mode intercepts HTTP redirect to app.opencelst.cv',
      (tester) async {
    final mockClient = MockClient((req) async {
      if (req.url.path == '/redir') {
        return http.Response.bytes(
          utf8.encode('<html><body>OK</body></html>'),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: http.Request('GET', Uri.parse('https://app.opencelst.cv/')),
        );
      }
      return http.Response.bytes(
        utf8.encode(
          '<html><head><title>入口</title></head>'
          '<body><a href="https://opencelst.cv/redir">跳转</a></body></html>',
        ),
        200,
        headers: const {'content-type': 'text/html; charset=utf-8'},
        request: req,
      );
    });

    final beforeSeq = OnlineAssessmentRouter.instance.seq;
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () {
                Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl: 'https://opencelst.cv',
                      useWebViewOverride: false,
                      httpClient: mockClient,
                    ),
                  ),
                );
              },
              child: const Text('root-http'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('root-http'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('跳转'));
    await tester.pumpAndSettle();

    expect(find.byType(InAppBrowserScreen), findsNothing);
    expect(find.text('root-http'), findsOneWidget);
    expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
  });

  testWidgets(
      'HomeScreen switches from account tab back to home on return event',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: CelstColors.theme(),
        home: HomeScreen(
          keyPool: XfKeyPool(),
          paperRepository: PaperRepository(),
          initialTab: HomeTab.account,
          onEnterSoundCheck: (_) {},
        ),
      ),
    );
    await tester.pump();
    expect(
      tester.widget<IndexedStack>(find.byType(IndexedStack)).index,
      HomeTab.account.index,
    );

    OnlineAssessmentRouter.instance.requestReturn('https://app.opencelst.cv/');
    await tester.pump();

    expect(
      tester.widget<IndexedStack>(find.byType(IndexedStack)).index,
      HomeTab.home.index,
    );
  });
}
