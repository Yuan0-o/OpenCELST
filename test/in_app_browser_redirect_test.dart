import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/browser/in_app_browser_download.dart';
import 'package:opencelst/core/browser/in_app_browser_store.dart';
import 'package:opencelst/core/browser/in_app_browser_theme.dart';
import 'package:opencelst/core/navigation/online_assessment_router.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/ui/ios/celst_toast.dart';
import 'package:opencelst/ui/screens/home_screen.dart';
import 'package:opencelst/ui/screens/in_app_browser_screen.dart';
import 'package:opencelst/ui/screens/settings_pages.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  Future<void> settleBounded(WidgetTester tester) async {
    await tester.pump();
    await tester.pumpAndSettle(
      const Duration(milliseconds: 100),
      EnginePhase.sendSemanticsUpdate,
      const Duration(seconds: 5),
    );
  }

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    InAppBrowserStore.instance.resetForTesting();
    CelstToast.clearAll();
    OnlineAssessmentRouter.instance.reset();
  });

  tearDown(() {
    CelstToast.clearAll();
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
    await settleBounded(tester);
    expect(find.text('open-online'), findsOneWidget);

    await tester.tap(find.text('open-online'));
    await settleBounded(tester);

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
    await settleBounded(tester);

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
    await settleBounded(tester);
    expect(find.byType(InAppBrowserScreen), findsOneWidget);
    expect(find.text('下载'), findsOneWidget);

    await tester.tap(find.text('下载'));
    await settleBounded(tester);
    expect(find.byType(InAppBrowserScreen), findsOneWidget);
    expect(find.text('在线测评'), findsOneWidget);

    await tester.tap(find.text('在线测评'));
    await settleBounded(tester);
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
    await settleBounded(tester);
    await tester.tap(find.text('跳转到测评'));
    await settleBounded(tester);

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
    await settleBounded(tester);
    await tester.tap(find.text('跳转'));
    await settleBounded(tester);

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

  group('in_app_browser_download helpers', () {
    test('isLikelyDownloadUrl detects binaries/releases and excludes pages', () {
      const positives = [
        'https://github.com/Yuan0-o/OpenCELST/releases/download/v1.0.0/OpenCELST-arm64.apk',
        'https://github.com/Yuan0-o/OpenCELST/releases/latest/download/OpenCELST-Setup-x64.exe',
        'https://objects.githubusercontent.com/abc/file',
        'https://example.com/archive/paper.zip',
        'https://example.com/get?id=1&download=1',
        'https://example.com/file?response-content-disposition=attachment%3B%20filename%3Da.pdf',
        'data:text/plain;base64,SGVsbG8=',
      ];
      for (final u in positives) {
        expect(isLikelyDownloadUrl(u), isTrue, reason: 'should download $u');
      }

      const negatives = [
        'https://opencelst.cv/download',
        'https://opencelst.cv/changelog',
        'https://example.com/index.html',
        'https://example.com/file.php?id=1',
        'https://app.opencelst.cv/',
        '',
      ];
      for (final u in negatives) {
        expect(isLikelyDownloadUrl(u), isFalse, reason: 'should NOT download $u');
      }
    });

    test('isDownloadHttpResponse handles content-disposition and MIME types', () {
      expect(
        isDownloadHttpResponse(
          {'Content-Disposition': 'attachment; filename="a.bin"'},
          'https://example.com/file',
        ),
        isTrue,
      );
      expect(
        isDownloadHttpResponse(
          {'content-type': 'application/octet-stream'},
          'https://example.com/file',
        ),
        isTrue,
      );
      expect(
        isDownloadHttpResponse(
          {'content-type': 'text/html; charset=utf-8'},
          'https://opencelst.cv/download',
        ),
        isFalse,
      );
      expect(
        isDownloadHttpResponse(
          {'content-type': 'application/vnd.android.package-archive'},
          'https://example.com/dl',
        ),
        isTrue,
      );
    });

    test('resolveDownloadFilename prioritizes RFC 5987, quoted, path, MIME', () {
      expect(
        resolveDownloadFilename(
          url: 'https://example.com/dl?id=1',
          contentDisposition: "attachment; filename*=UTF-8''%E8%AF%95%E5%8D%B7.zip",
        ),
        '试卷.zip',
      );
      expect(
        resolveDownloadFilename(
          url: 'https://example.com/dl',
          contentDisposition: 'attachment; filename="app:v1?.apk"',
        ),
        'app_v1_.apk',
      );
      expect(
        resolveDownloadFilename(
          url: 'https://example.com/releases/OpenCELST.AppImage',
        ),
        'OpenCELST.AppImage',
      );
      expect(
        resolveDownloadFilename(
          url: 'https://example.com/',
          contentType: 'application/pdf',
        ),
        'download.pdf',
      );
    });

    test('formatByteSize, normalizeBrowserInputUrl, decodeDataUrl', () {
      expect(formatByteSize(512), '512 B');
      expect(formatByteSize(2048), '2.0 KB');
      expect(formatByteSize(5 * 1024 * 1024), '5.0 MB');
      expect(normalizeBrowserInputUrl('https://opencelst.cv'), 'https://opencelst.cv');
      expect(normalizeBrowserInputUrl('opencelst.cv/download'), 'https://opencelst.cv/download');
      expect(
        normalizeBrowserInputUrl('OpenCELST 英语'),
        startsWith('https://www.bing.com/search?q='),
      );
      expect(
        browserSearchEngineFromId('bing_global'),
        BrowserSearchEngine.bing,
      );
      expect(browserSearchEngineFromId('unknown'), BrowserSearchEngine.bing);
      expect(
        buildBrowserSearchUrl('谷歌', engine: BrowserSearchEngine.bing),
        'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
      );
      expect(
        buildBrowserSearchUrl('谷歌', engine: BrowserSearchEngine.baidu),
        'https://m.baidu.com/s?word=%E8%B0%B7%E6%AD%8C',
      );
      expect(
        buildBrowserSearchUrl('谷歌', engine: BrowserSearchEngine.google),
        'https://www.google.com/search?q=%E8%B0%B7%E6%AD%8C',
      );
      expect(
        buildBrowserSearchUrl('谷歌', engine: BrowserSearchEngine.duckduckgo),
        'https://duckduckgo.com/?q=%E8%B0%B7%E6%AD%8C',
      );
      expect(
        normalizeBrowserInputUrl('flutter', engine: BrowserSearchEngine.google),
        'https://www.google.com/search?q=flutter',
      );
      expect(
        extractSearchQueryFromUrl('https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&mkt=zh-CN'),
        '谷歌',
      );
      expect(
        extractSearchQueryFromUrl('https://m.baidu.com/s?word=flutter'),
        'flutter',
      );
      expect(
        extractSearchQueryFromUrl('https://www.google.com/search?q=dart'),
        'dart',
      );
      expect(
        extractSearchQueryFromUrl('https://duckduckgo.com/?q=opencelst'),
        'opencelst',
      );
      expect(extractSearchQueryFromUrl('https://opencelst.cv/changelog'), isNull);
      final decoded = decodeDataUrl('data:text/plain;base64,SGVsbG8=');
      expect(decoded, isNotNull);
      expect(decoded!.mimeType, 'text/plain');
      expect(utf8.decode(decoded.bytes), 'Hello');
    });
  });

  group('Chrome UI and reader download manager', () {
    testWidgets('omnibox navigates, downloads binary links, deduplicates, and opens sheets',
        (tester) async {
      final tmpDir = Directory.systemTemp.createTempSync('oc-browser-test-');
      addTearDown(() {
        if (tmpDir.existsSync()) {
          tmpDir.deleteSync(recursive: true);
        }
      });

      final mockClient = MockClient((req) async {
        if (req.url.path == '/page2') {
          return http.Response.bytes(
            utf8.encode(
              '<html><head><title>第二页</title></head>'
              '<body><h1>已通过地址栏跳转</h1></body></html>',
            ),
            200,
            headers: const {'content-type': 'text/html; charset=utf-8'},
            request: req,
          );
        }
        if (req.url.path == '/files/app.apk') {
          return http.Response.bytes(
            utf8.encode('FAKE-APK-BYTES'),
            200,
            headers: const {
              'content-type': 'application/vnd.android.package-archive',
            },
            request: req,
          );
        }
        if (req.url.path == '/export') {
          return http.Response.bytes(
            utf8.encode('PDF-BINARY'),
            200,
            headers: const {
              'content-type': 'application/octet-stream',
              'content-disposition': 'attachment; filename="report.pdf"',
            },
            request: req,
          );
        }
        return http.Response.bytes(
          utf8.encode(
            '<html><head><title>下载中心</title></head>'
            '<body>'
            '<a href="https://opencelst.cv/files/app.apk">下载 APK</a>'
            '<a href="https://opencelst.cv/export">导出报告</a>'
            '</body></html>',
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: req,
        );
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: InAppBrowserScreen(
            initialUrl: 'https://opencelst.cv/download',
            useWebViewOverride: false,
            httpClient: mockClient,
            downloadDirectoryOverride: tmpDir.path,
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));

      Future<void> waitForFile(String path) async {
        final f = File(path);
        for (var i = 0; i < 40; i++) {
          if (f.existsSync() && f.lengthSync() > 0) break;
          await tester.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 25)),
          );
          await tester.pump();
        }
        await tester.pump(const Duration(milliseconds: 120));
      }

      // Trigger first APK download and verify banner + file on disk.
      await tester.tap(find.text('下载 APK'));
      await waitForFile('${tmpDir.path}${Platform.pathSeparator}app.apk');
      expect(find.byKey(const Key('chrome-download-banner')), findsOneWidget);
      expect(File('${tmpDir.path}${Platform.pathSeparator}app.apk').existsSync(), isTrue);

      // Trigger second APK download and verify deduplicated filename.
      await tester.tap(find.text('下载 APK'));
      await waitForFile('${tmpDir.path}${Platform.pathSeparator}app (1).apk');
      expect(
        File('${tmpDir.path}${Platform.pathSeparator}app (1).apk').existsSync(),
        isTrue,
      );

      // Trigger Content-Disposition attachment download (no URL extension).
      await tester.tap(find.text('导出报告'));
      await waitForFile('${tmpDir.path}${Platform.pathSeparator}report.pdf');
      expect(
        File('${tmpDir.path}${Platform.pathSeparator}report.pdf').existsSync(),
        isTrue,
      );

      // Open downloads sheet.
      await tester.tap(find.byKey(const Key('chrome-downloads-button')));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('下载记录'), findsOneWidget);
      Navigator.of(tester.element(find.text('下载记录'))).pop();
      await tester.pump(const Duration(milliseconds: 400));

      // Open Chrome more menu sheet.
      await tester.tap(find.byKey(const Key('chrome-more-menu-button')));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('在系统浏览器中打开'), findsOneWidget);
      Navigator.of(tester.element(find.text('在系统浏览器中打开'))).pop();
      await tester.pump(const Duration(milliseconds: 400));

      // Navigate via Chrome omnibox.
      final omnibox = find.byKey(const Key('chrome-omnibox-input'));
      expect(omnibox, findsOneWidget);
      await tester.enterText(omnibox, 'https://opencelst.cv/page2');
      await tester.testTextInput.receiveAction(TextInputAction.go);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.text('已通过地址栏跳转'), findsOneWidget);
    });
  });

  group('isBingHomeUrl', () {
    test('matches Bing homepage URLs and excludes search/subpages/other hosts', () {
      const positives = [
        'https://cn.bing.com',
        'https://cn.bing.com/',
        'https://www.bing.com?mkt=zh-CN',
        'https://www.bing.com/?mkt=zh-CN&FORM=BEHPTB',
      ];
      for (final url in positives) {
        expect(isBingHomeUrl(url), isTrue, reason: 'should match $url');
      }

      const negatives = [
        'https://cn.bing.com/search?q=OpenCELST',
        'https://www.bing.com/search?q=flutter',
        'https://www.bing.com/images/search?q=cat',
        'https://opencelst.cv',
        'https://notbing.com/',
      ];
      for (final url in negatives) {
        expect(isBingHomeUrl(url), isFalse, reason: 'should NOT match $url');
      }
    });
  });

  group('Bing homepage exit & mobile toolbar regressions', () {
    http.Client makeMockClient({Map<String, int>? hits}) {
      return MockClient((req) async {
        final key = '${req.url.host}${req.url.path}';
        hits?.update(key, (v) => v + 1, ifAbsent: () => 1);
        if (req.url.host.endsWith('bing.com')) {
          return http.Response.bytes(
            utf8.encode(
              '<html><head><title>必应</title></head>'
              '<body><h1>必应首页</h1></body></html>',
            ),
            200,
            headers: const {'content-type': 'text/html; charset=utf-8'},
            request: req,
          );
        }
        if (req.url.path == '/download') {
          return http.Response.bytes(
            utf8.encode(
              '<html><head><title>下载页</title></head>'
              '<body><h1>OpenCELST 下载页</h1></body></html>',
            ),
            200,
            headers: const {'content-type': 'text/html; charset=utf-8'},
            request: req,
          );
        }
        return http.Response.bytes(
          utf8.encode(
            '<html><head><title>官网</title></head>'
            '<body><h1>OpenCELST 官网</h1>'
            '<a href="https://opencelst.cv/download">进入下载</a></body></html>',
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: req,
        );
      });
    }

    testWidgets(
        'mobile close, system back, and bottom back exit cleanly from Bing home and non-Bing page',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final mockClient = makeMockClient();

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => Column(
                children: [
                  ElevatedButton(
                    onPressed: () => Navigator.of(ctx).push(
                      MaterialPageRoute<void>(
                        builder: (_) => InAppBrowserScreen(
                          initialUrl: 'https://www.bing.com?mkt=zh-CN',
                          useWebViewOverride: false,
                          httpClient: mockClient,
                        ),
                      ),
                    ),
                    child: const Text('open-bing'),
                  ),
                  ElevatedButton(
                    onPressed: () => Navigator.of(ctx).push(
                      MaterialPageRoute<void>(
                        builder: (_) => InAppBrowserScreen(
                          initialUrl: 'https://opencelst.cv',
                          useWebViewOverride: false,
                          httpClient: mockClient,
                        ),
                      ),
                    ),
                    child: const Text('open-site'),
                  ),
                ],
              ),
            ),
          ),
        ),
      );

      // 1. Top bar X close button exits from Bing home.
      await tester.tap(find.text('open-bing'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsOneWidget);
      await tester.tap(find.byKey(const Key('chrome-close-button')));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);

      // 2. Top bar X close button exits from a non-Bing page.
      await tester.tap(find.text('open-site'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsOneWidget);
      await tester.tap(find.byKey(const Key('chrome-close-button')));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);

      // 3. System back exits cleanly from Bing home.
      await tester.tap(find.text('open-bing'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsOneWidget);
      await tester.binding.handlePopRoute();
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);

      // 4. Bottom-bar back button exits cleanly from Bing home.
      await tester.tap(find.text('open-bing'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsOneWidget);
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);
    });

    testWidgets(
        'back navigation steps download -> site -> Bing home -> app without ping-pong',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final mockClient = makeMockClient();

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl: 'https://opencelst.cv',
                      useWebViewOverride: false,
                      httpClient: mockClient,
                    ),
                  ),
                ),
                child: const Text('open-root'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('open-root'));
      await settleBounded(tester);
      expect(find.text('OpenCELST 官网'), findsOneWidget);

      await tester.tap(find.text('进入下载'));
      await settleBounded(tester);
      expect(find.text('OpenCELST 下载页'), findsOneWidget);

      // Back -> opencelst.cv
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.text('OpenCELST 官网'), findsOneWidget);

      // Back -> custom clean Start Page (cn.bing.com)
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byKey(const Key('browser-start-page')), findsOneWidget);
      expect(find.byKey(const Key('browser-home-search-input')), findsOneWidget);

      // Back on Start Page -> returns cleanly to parent app
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);
      expect(find.text('open-root'), findsOneWidget);
    });

    testWidgets('mobile top and bottom toolbar controls all work on custom Start Page',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      String? copiedText;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        SystemChannels.platform,
        (MethodCall call) async {
          if (call.method == 'Clipboard.setData') {
            final args = call.arguments as Map<dynamic, dynamic>?;
            copiedText = args?['text']?.toString();
          }
          return null;
        },
      );
      addTearDown(() {
        tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          SystemChannels.platform,
          null,
        );
      });

      final hits = <String, int>{};
      final mockClient = makeMockClient(hits: hits);

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => Navigator.of(ctx).push(
                  MaterialPageRoute<void>(
                    builder: (_) => InAppBrowserScreen(
                      initialUrl: 'https://www.bing.com?mkt=zh-CN',
                      useWebViewOverride: false,
                      httpClient: mockClient,
                    ),
                  ),
                ),
                child: const Text('launch-browser'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('launch-browser'));
      await settleBounded(tester);
      expect(find.byKey(const Key('browser-start-page')), findsOneWidget);
      expect(find.byKey(const Key('browser-home-search-input')), findsOneWidget);
      expect(find.text('纯净搜索'), findsOneWidget);
      expect(find.textContaining('必应引擎'), findsNothing);
      expect(find.textContaining('无广告纯净模式'), findsNothing);
      // Zero network requests to Bing's bloated homepage HTML!
      expect(hits['www.bing.com/'] ?? hits['www.bing.com'] ?? 0, 0);

      // 1. Refresh button stays cleanly on Start Page without fetching Bing HTML.
      await tester.tap(find.byTooltip('刷新').first);
      await settleBounded(tester);
      expect(find.byKey(const Key('browser-start-page')), findsOneWidget);
      expect(hits['www.bing.com/'] ?? hits['www.bing.com'] ?? 0, 0);

      // 2. Downloads button opens sheet and stays open.
      await tester.tap(find.byKey(const Key('chrome-downloads-button')));
      await settleBounded(tester);
      expect(find.text('下载记录'), findsOneWidget);
      Navigator.of(tester.element(find.text('下载记录'))).pop();
      await settleBounded(tester);

      // 3. More menu opens sheet and stays open.
      await tester.tap(find.byKey(const Key('chrome-more-menu-button')));
      await settleBounded(tester);
      expect(find.text('在系统浏览器中打开'), findsOneWidget);
      Navigator.of(tester.element(find.text('在系统浏览器中打开'))).pop();
      await settleBounded(tester);

      // 4. Copy link copies URL and shows toast.
      await tester.tap(find.byTooltip('复制链接'));
      await tester.pump(const Duration(milliseconds: 200));
      expect(copiedText, 'https://www.bing.com?mkt=zh-CN');
      expect(find.text('已复制链接'), findsOneWidget);
      CelstToast.clearAll();
      await tester.pump();

      // 5. Tab switcher opens, adds tab 2, back closes tab 2 back to tab 1.
      await tester.tap(find.byTooltip('标签页'));
      await settleBounded(tester);
      expect(find.text('标签页（1）'), findsOneWidget);
      await tester.tap(find.text('+ 新建'));
      await settleBounded(tester);
      expect(find.text('2'), findsOneWidget);

      // Navigate via omnibox on tab 2.
      final omnibox = find.byKey(const Key('chrome-omnibox-input'));
      await tester.enterText(omnibox, 'https://opencelst.cv/download');
      await tester.testTextInput.receiveAction(TextInputAction.go);
      await settleBounded(tester);
      expect(find.text('OpenCELST 下载页'), findsOneWidget);

      // Back steps tab 2 to custom Start Page, next back closes tab 2 to tab 1.
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byKey(const Key('browser-start-page')), findsOneWidget);

      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsOneWidget);
      expect(find.text('1'), findsOneWidget);

      // Back on tab 1 (Start Page) exits back to the app.
      await tester.tap(find.byTooltip('返回'));
      await settleBounded(tester);
      expect(find.byType(InAppBrowserScreen), findsNothing);
      expect(find.text('launch-browser'), findsOneWidget);
    });

    testWidgets('custom Start Page submits search queries to Bing engine',
        (tester) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      String? requestedUrl;
      final mockClient = MockClient((req) async {
        requestedUrl = req.url.toString();
        return http.Response.bytes(
          utf8.encode(
            '<html><head><title>Gemini - 必应</title></head>'
            '<body><h1>搜索结果：Gemini</h1></body></html>',
          ),
          200,
          headers: const {'content-type': 'text/html; charset=utf-8'},
          request: req,
        );
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: CelstColors.theme(),
          home: InAppBrowserScreen(
            initialUrl: kBrowserHomeUrl,
            useWebViewOverride: false,
            httpClient: mockClient,
          ),
        ),
      );
      await settleBounded(tester);
      expect(find.byKey(const Key('browser-start-page')), findsOneWidget);
      expect(requestedUrl, isNull);

      await tester.enterText(
        find.byKey(const Key('browser-home-search-input')),
        'Gemini',
      );
      await tester.pump();
      await tester.tap(find.byKey(const Key('browser-home-search-submit')));
      await settleBounded(tester);

      expect(requestedUrl, 'https://www.bing.com/search?q=Gemini');
      expect(find.text('搜索结果：Gemini'), findsOneWidget);
    });

    testWidgets(
      'Start Page search engine chip persists and More menu re-runs query on new engine',
      (tester) async {
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        SharedPreferences.setMockInitialValues({});
        InAppBrowserStore.instance.resetForTesting();
        addTearDown(() => InAppBrowserStore.instance.resetForTesting());

        String? requestedUrl;
        final mockClient = MockClient((req) async {
          requestedUrl = req.url.toString();
          return http.Response.bytes(
            utf8.encode(
              '<html><head><title>Gemini - Search</title></head>'
              '<body><h1>结果：Gemini</h1></body></html>',
            ),
            200,
            headers: const {'content-type': 'text/html; charset=utf-8'},
            request: req,
          );
        });

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: InAppBrowserScreen(
              initialUrl: kBrowserHomeUrl,
              useWebViewOverride: false,
              httpClient: mockClient,
            ),
          ),
        );
        await settleBounded(tester);

        expect(
          find.byKey(const Key('browser-engine-chip-bing_global')),
          findsNothing,
        );
        expect(BrowserSearchEngine.values.length, 4);
        final yBing = tester
            .getCenter(find.byKey(const Key('browser-engine-chip-bing')))
            .dy;
        for (final eng in BrowserSearchEngine.values) {
          final y = tester
              .getCenter(find.byKey(Key('browser-engine-chip-${eng.id}')))
              .dy;
          expect((y - yBing).abs(), lessThan(1.0));
        }

        await tester.tap(find.byKey(const Key('browser-engine-chip-baidu')));
        await settleBounded(tester);
        expect(
          InAppBrowserStore.instance.searchEngine,
          BrowserSearchEngine.baidu,
        );

        await tester.enterText(
          find.byKey(const Key('browser-home-search-input')),
          'Gemini',
        );
        await tester.pump();
        await tester.tap(find.byKey(const Key('browser-home-search-submit')));
        await settleBounded(tester);

        expect(
          requestedUrl,
          'https://m.baidu.com/s?word=Gemini',
        );

        await tester.tap(find.byKey(const Key('chrome-more-menu-button')));
        await settleBounded(tester);
        await tester.tap(find.text('搜索引擎'));
        await settleBounded(tester);
        await tester.tap(find.byKey(const Key('browser-engine-option-google')));
        await settleBounded(tester);

        expect(
          InAppBrowserStore.instance.searchEngine,
          BrowserSearchEngine.google,
        );
        expect(requestedUrl, 'https://www.google.com/search?q=Gemini');
      },
    );
  });

  group('Web disables in-app browser', () {
    testWidgets(
      'openInAppBrowser uses external opener on Web and copies link on failure',
      (tester) async {
        final openedUrls = <String>[];
        var shouldSucceed = true;
        String? copiedText;

        final messenger =
            TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
          if (call.method == 'Clipboard.setData') {
            final args = call.arguments as Map<dynamic, dynamic>?;
            copiedText = args?['text']?.toString();
          }
          return null;
        });
        addTearDown(
          () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
        );

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: Scaffold(
              body: Builder(
                builder: (ctx) => ElevatedButton(
                  onPressed: () => openInAppBrowser(
                    ctx,
                    'https://opencelst.cv/changelog',
                    isWebOverride: true,
                    externalUrlOpener: (url) async {
                      openedUrls.add(url);
                      return shouldSucceed;
                    },
                  ),
                  child: const Text('open-changelog'),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.text('open-changelog'));
        await settleBounded(tester);
        expect(openedUrls, ['https://opencelst.cv/changelog']);
        expect(find.byType(InAppBrowserScreen), findsNothing);
        expect(copiedText, isNull);

        shouldSucceed = false;
        await tester.tap(find.text('open-changelog'));
        await tester.pump(const Duration(milliseconds: 200));
        expect(openedUrls, [
          'https://opencelst.cv/changelog',
          'https://opencelst.cv/changelog',
        ]);
        expect(find.byType(InAppBrowserScreen), findsNothing);
        expect(copiedText, 'https://opencelst.cv/changelog');
        expect(
          find.text('已复制链接，请在浏览器中打开：https://opencelst.cv/changelog'),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'openInAppBrowser on Web still returns to root for online assessment URLs',
      (tester) async {
        final beforeSeq = OnlineAssessmentRouter.instance.seq;
        var openerCalled = false;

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
                            onPressed: () => openInAppBrowser(
                              subCtx,
                              'https://app.opencelst.cv',
                              isWebOverride: true,
                              externalUrlOpener: (_) async {
                                openerCalled = true;
                                return true;
                              },
                            ),
                            child: const Text('open-online-web'),
                          ),
                        ),
                      ),
                    );
                  },
                  child: const Text('go-sub-web'),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.text('go-sub-web'));
        await settleBounded(tester);
        await tester.tap(find.text('open-online-web'));
        await settleBounded(tester);

        expect(openerCalled, isFalse);
        expect(find.byType(InAppBrowserScreen), findsNothing);
        expect(find.text('go-sub-web'), findsOneWidget);
        expect(OnlineAssessmentRouter.instance.seq, greaterThan(beforeSeq));
        expect(
          OnlineAssessmentRouter.instance.lastEvent?.target,
          OnlineAssessmentTarget.home,
        );
      },
    );

    testWidgets(
      'direct InAppBrowserScreen on Web delegates externally and pops immediately',
      (tester) async {
        final openedUrls = <String>[];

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
                          initialUrl: 'https://opencelst.cv/changelog',
                          isWebOverride: true,
                          externalUrlOpener: (url) async {
                            openedUrls.add(url);
                            return true;
                          },
                        ),
                      ),
                    );
                  },
                  child: const Text('push-web-browser'),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.text('push-web-browser'));
        await tester.pump();
        await settleBounded(tester);

        expect(openedUrls, ['https://opencelst.cv/changelog']);
        expect(find.byType(InAppBrowserScreen), findsNothing);
        expect(find.text('push-web-browser'), findsOneWidget);
      },
    );

    testWidgets(
      'SettingsPage hides 内置浏览器 and 工具 on Web and shows them on native',
      (tester) async {
        final auth = AuthController(
          apiBaseUrlProvider: () => 'https://api.opencelst.cv',
          client: MockClient((_) async => http.Response('{"ok":false}', 401)),
        );
        addTearDown(auth.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: SettingsPage(
              authController: auth,
              isWeb: true,
            ),
          ),
        );
        await settleBounded(tester);
        expect(find.text('工具'), findsNothing);
        expect(find.text('内置浏览器'), findsNothing);

        await tester.pumpWidget(
          MaterialApp(
            theme: CelstColors.theme(),
            home: SettingsPage(
              authController: auth,
              isWeb: false,
            ),
          ),
        );
        await settleBounded(tester);
        expect(find.text('工具'), findsOneWidget);
        expect(find.text('内置浏览器'), findsOneWidget);
      },
    );
  });

  group('In-app browser theme follows app theme', () {
    test('buildBrowserThemeSyncJs emits dark and light theme sync scripts', () {
      final darkJs = buildBrowserThemeSyncJs(isDark: true);
      expect(darkJs, contains('var isDark=true;'));
      expect(darkJs, contains('matchMedia'));
      expect(darkJs, contains('__ocApplyHostTheme'));
      expect(darkJs, contains('color-scheme'));
      expect(darkJs, contains('prefers-color-scheme'));
      expect(darkJs, contains('data-oc-auto-dark'));
      expect(darkJs, isNot(contains('filter: invert')));
      expect(darkJs, contains('data-oc-dark-surface'));
      expect(darkJs, contains('.b_scopebar ul::after'));
      expect(darkJs, contains('#progLoadGif'));
      expect(darkJs, contains('__ocRefreshDarkSurfaces'));
      expect(darkJs, contains('#sb_form'));
      expect(darkJs, contains('.b_serphb'));
      expect(darkJs, contains('#b_icon_spyglass'));
      expect(darkJs, contains('.oc-bing-empty-chip'));

      final lightJs = buildBrowserThemeSyncJs(isDark: false);
      expect(lightJs, contains('var isDark=false;'));
      expect(lightJs, contains('matchMedia'));
      expect(lightJs, contains('__ocApplyHostTheme'));
      expect(lightJs, contains('color-scheme'));
      expect(lightJs, contains('data-oc-auto-dark'));
      expect(lightJs, contains("removeAttribute('data-oc-auto-dark')"));
      expect(lightJs, isNot(contains('filter: invert')));
    });

    test('isBingRedirectBounce detects same-query Bing rdr=1 redirects only', () {
      expect(
        isBingRedirectBounce(
          'https://cn.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
          'https://cn.bing.com/search?q=%E8%B0%B7%E6%AD%8C&rdr=1&rdrig=ABC',
        ),
        isTrue,
      );
      expect(
        isBingRedirectBounce(
          'https://www.bing.com/search?q=flutter',
          'https://www.bing.com/search?q=flutter&rdr=1',
        ),
        isTrue,
      );
      expect(
        isBingRedirectBounce(
          'https://cn.bing.com/search?q=a',
          'https://cn.bing.com/search?q=b&rdr=1',
        ),
        isFalse,
      );
      expect(
        isBingRedirectBounce(
          'https://cn.bing.com/search?q=flutter&rdr=1',
          'https://cn.bing.com/search?q=flutter&rdr=1&rdrig=XYZ',
        ),
        isFalse,
      );
      expect(
        isBingRedirectBounce(
          'https://example.com/search?q=flutter',
          'https://example.com/search?q=flutter&rdr=1',
        ),
        isFalse,
      );
      expect(
        isBingRedirectBounce(
          'https://cn.bing.com/',
          'https://cn.bing.com/search?q=flutter&rdr=1',
        ),
        isFalse,
      );
    });

    test('buildBingNoResultsRecoveryUrl and isBingSearchRecoveryTransition', () {
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&mkt=zh-CN',
          hasCnSwitch: true,
        ),
        'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
        ),
        'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://www.bing.com/search?q=flutter&setmkt=en-US&setlang=zh-Hans',
        ),
        isNull,
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://www.bing.com/search?q=flutter&setmkt=en-US&mkt=zh-CN',
          hasCnSwitch: true,
        ),
        'https://www.bing.com/search?q=flutter&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://cn.bing.com/search?q=%E8%B0%B7%E6%AD%8C',
          hasCnSwitch: true,
        ),
        'https://cn.bing.com/search?q=%E8%B0%B7%E6%AD%8C&ensearch=1&oc_recover=1',
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://cn.bing.com/search?q=%E8%B0%B7%E6%AD%8C&ensearch=1',
          hasCnSwitch: true,
        ),
        isNull,
      );
      expect(
        buildBingNoResultsRecoveryUrl(
          'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&oc_recover=1',
          hasCnSwitch: true,
        ),
        isNull,
      );
      expect(
        buildBingNoResultsRecoveryUrl('https://www.bing.com/?mkt=zh-CN'),
        isNull,
      );
      expect(
        buildBingNoResultsRecoveryUrl('https://www.bing.com/search?q='),
        isNull,
      );
      expect(
        buildBingNoResultsRecoveryUrl('https://example.com/search?q=flutter'),
        isNull,
      );

      expect(
        isBingSearchRecoveryTransition(
          'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&mkt=zh-CN',
          'https://www.bing.com/search?q=%E8%B0%B7%E6%AD%8C&setmkt=en-US&setlang=zh-Hans&oc_recover=1',
        ),
        isTrue,
      );
      expect(
        isBingSearchRecoveryTransition(
          'https://www.bing.com/search?q=a',
          'https://www.bing.com/search?q=b&oc_recover=1',
        ),
        isFalse,
      );
      expect(
        isBingSearchRecoveryTransition(
          'https://www.bing.com/search?q=a&oc_recover=1',
          'https://www.bing.com/search?q=a&oc_recover=1&rdr=1',
        ),
        isFalse,
      );
    });

    testWidgets(
      'InAppBrowserScreen dynamically follows ThemeMode on start page and reader page',
      (tester) async {
        final themeMode = ValueNotifier<ThemeMode>(ThemeMode.light);
        addTearDown(themeMode.dispose);

        final mockClient = MockClient((req) async {
          return http.Response.bytes(
            utf8.encode(
              '<html><head><title>阅读测试</title></head>'
              '<body><h1>主题同步页面</h1><p>正文内容</p></body></html>',
            ),
            200,
            headers: const {'content-type': 'text/html; charset=utf-8'},
            request: req,
          );
        });

        await tester.pumpWidget(
          ValueListenableBuilder<ThemeMode>(
            valueListenable: themeMode,
            builder: (context, mode, _) => MaterialApp(
              theme: CelstColors.theme(),
              darkTheme: CelstColors.darkTheme(),
              themeMode: mode,
              home: InAppBrowserScreen(
                key: const ValueKey('start-theme-browser'),
                initialUrl: 'https://cn.bing.com',
                useWebViewOverride: false,
                isWebOverride: false,
                httpClient: mockClient,
              ),
            ),
          ),
        );
        await settleBounded(tester);

        // Start page: light -> dark -> light without recreating screen.
        final startScaffoldLight = tester.widget<Scaffold>(find.byType(Scaffold));
        expect(startScaffoldLight.backgroundColor, Colors.transparent);
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isFalse,
        );

        themeMode.value = ThemeMode.dark;
        await settleBounded(tester);
        final startScaffoldDark = tester.widget<Scaffold>(find.byType(Scaffold));
        expect(startScaffoldDark.backgroundColor, Colors.transparent);
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isTrue,
        );

        themeMode.value = ThemeMode.light;
        await settleBounded(tester);
        expect(
          tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor,
          Colors.transparent,
        );
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isFalse,
        );

        // Reader page: light -> dark -> light without recreating screen.
        final readerThemeMode = ValueNotifier<ThemeMode>(ThemeMode.light);
        addTearDown(readerThemeMode.dispose);
        await tester.pumpWidget(
          ValueListenableBuilder<ThemeMode>(
            valueListenable: readerThemeMode,
            builder: (context, mode, _) => MaterialApp(
              theme: CelstColors.theme(),
              darkTheme: CelstColors.darkTheme(),
              themeMode: mode,
              home: InAppBrowserScreen(
                key: const ValueKey('reader-theme-browser'),
                initialUrl: 'https://opencelst.cv/changelog',
                useWebViewOverride: false,
                isWebOverride: false,
                httpClient: mockClient,
              ),
            ),
          ),
        );
        await settleBounded(tester);
        expect(find.text('主题同步页面'), findsOneWidget);
        expect(
          tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor,
          CelstPalette.light.canvasBg,
        );
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isFalse,
        );

        readerThemeMode.value = ThemeMode.dark;
        await settleBounded(tester);
        expect(
          tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor,
          CelstPalette.dark.canvasBg,
        );
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isTrue,
        );

        readerThemeMode.value = ThemeMode.light;
        await settleBounded(tester);
        expect(
          tester.widget<Scaffold>(find.byType(Scaffold)).backgroundColor,
          CelstPalette.light.canvasBg,
        );
        expect(
          CelstColors.of(tester.element(find.byType(Scaffold))).isDark,
          isFalse,
        );
      },
    );
  });
}
