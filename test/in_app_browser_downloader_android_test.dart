@TestOn('vm')
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/browser/in_app_browser_download.dart';
import 'package:opencelst/core/browser/in_app_browser_downloader_io.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const browserChannel = MethodChannel('cv.opencelst.app/browser');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() {
    debugForceAndroidDownloadsForTest = true;
  });

  tearDown(() {
    debugForceAndroidDownloadsForTest = null;
    messenger.setMockMethodCallHandler(browserChannel, null);
  });

  test('HTTP download exports staging file via saveFileToDownloads and cleans up',
      () async {
    final payload = utf8.encode('FAKE-ANDROID-APK-PAYLOAD-1234567890');
    String? capturedSourcePath;
    String? capturedFilename;
    String? capturedMime;
    List<int>? capturedBytes;

    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'saveFileToDownloads') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        capturedSourcePath = args['sourcePath'] as String?;
        capturedFilename = args['filename'] as String?;
        capturedMime = args['mimeType'] as String?;
        final srcFile = File(capturedSourcePath!);
        expect(srcFile.existsSync(), isTrue);
        capturedBytes = srcFile.readAsBytesSync();
        return <String, Object?>{
          'uri': 'content://media/external/downloads/99',
          'displayName': 'app (1).apk',
          'size': capturedBytes!.length,
        };
      }
      return null;
    });

    final client = MockClient((req) async {
      return http.Response.bytes(
        payload,
        200,
        headers: const {
          'content-type': 'application/vnd.android.package-archive',
        },
        request: req,
      );
    });

    final result = await executeBrowserDownload(
      request: const BrowserDownloadRequest(
        url: 'https://github.com/Yuan0-o/OpenCELST/releases/download/preview/app.apk',
      ),
      httpClient: client,
      onProgress: (_, __, ___) {},
    );

    expect(result.status, BrowserDownloadStatus.completed);
    expect(result.savedPath, 'content://media/external/downloads/99');
    expect(result.filename, 'app (1).apk');
    expect(result.receivedBytes, payload.length);
    expect(capturedFilename, 'app.apk');
    expect(capturedMime, 'application/vnd.android.package-archive');
    expect(capturedBytes, payload);
    expect(capturedSourcePath, isNotNull);
    expect(File(capturedSourcePath!).existsSync(), isFalse);
  });

  test('HTTP download fails and cleans staging file when Android export fails',
      () async {
    final payload = utf8.encode('APK-BYTES');

    for (final mode in ['null', 'missing', 'mismatch']) {
      String? capturedSourcePath;
      messenger.setMockMethodCallHandler(browserChannel, (call) async {
        if (call.method == 'saveFileToDownloads') {
          final args = Map<String, dynamic>.from(call.arguments as Map);
          capturedSourcePath = args['sourcePath'] as String?;
          if (mode == 'null') return null;
          if (mode == 'missing') throw MissingPluginException('missing');
          return <String, Object?>{
            'uri': 'content://media/external/downloads/100',
            'displayName': 'app.apk',
            'size': payload.length - 1,
          };
        }
        return null;
      });

      final client = MockClient((req) async {
        return http.Response.bytes(
          payload,
          200,
          headers: const {
            'content-type': 'application/vnd.android.package-archive',
          },
          request: req,
        );
      });

      final result = await executeBrowserDownload(
        request: const BrowserDownloadRequest(
          url: 'https://example.com/app.apk',
        ),
        httpClient: client,
        onProgress: (_, __, ___) {},
      );

      expect(result.status, BrowserDownloadStatus.failed, reason: 'mode=$mode');
      expect(result.savedPath, isNull, reason: 'mode=$mode');
      expect(capturedSourcePath, isNotNull, reason: 'mode=$mode');
      expect(
        File(capturedSourcePath!).existsSync(),
        isFalse,
        reason: 'staging file should be removed for mode=$mode',
      );
    }
  });

  test('data URL download fails on Android when saveBytesToDownloads returns null',
      () async {
    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'saveBytesToDownloads') {
        return null;
      }
      return null;
    });

    final result = await executeBrowserDownload(
      request: const BrowserDownloadRequest(
        url: 'data:text/plain;base64,SGVsbG8=',
        suggestedFilename: 'hello.txt',
      ),
      onProgress: (_, __, ___) {},
    );

    expect(result.status, BrowserDownloadStatus.failed);
    expect(result.savedPath, isNull);
  });

  test('saveStreamedBrowserDownload exports via saveFileToDownloads and handles failure',
      () async {
    final payload = utf8.encode('STREAMED-BINARY-DATA');
    String? lastSourcePath;
    var shouldFail = false;

    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'saveFileToDownloads') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        lastSourcePath = args['sourcePath'] as String?;
        if (shouldFail) return null;
        return <String, Object?>{
          'uri': 'content://media/external/downloads/101',
          'displayName': 'streamed.bin',
          'size': payload.length,
        };
      }
      return null;
    });

    final okResp = http.StreamedResponse(
      Stream<List<int>>.value(payload),
      200,
      contentLength: payload.length,
      headers: const {
        'content-type': 'application/octet-stream',
        'content-disposition': 'attachment; filename="streamed.bin"',
      },
    );

    final okResult = await saveStreamedBrowserDownload(
      response: okResp,
      url: 'https://example.com/streamed.bin',
      onProgress: (_, __, ___) {},
    );

    expect(okResult.status, BrowserDownloadStatus.completed);
    expect(okResult.savedPath, 'content://media/external/downloads/101');
    expect(okResult.filename, 'streamed.bin');
    expect(lastSourcePath, isNotNull);
    expect(File(lastSourcePath!).existsSync(), isFalse);

    shouldFail = true;
    final failResp = http.StreamedResponse(
      Stream<List<int>>.value(payload),
      200,
      contentLength: payload.length,
      headers: const {
        'content-type': 'application/octet-stream',
        'content-disposition': 'attachment; filename="streamed.bin"',
      },
    );

    final failResult = await saveStreamedBrowserDownload(
      response: failResp,
      url: 'https://example.com/streamed.bin',
      onProgress: (_, __, ___) {},
    );

    expect(failResult.status, BrowserDownloadStatus.failed);
    expect(failResult.savedPath, isNull);
    expect(File(lastSourcePath!).existsSync(), isFalse);
  });

  test('deleteDownloadedFile delegates content URI deletion on Android', () async {
    String? deletedUri;
    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'deleteDownloadedFile') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        deletedUri = args['uri'] as String?;
        return true;
      }
      return false;
    });

    final ok = await deleteDownloadedFile('content://media/external/downloads/99');
    expect(ok, isTrue);
    expect(deletedUri, 'content://media/external/downloads/99');
  });

  test('truncated HTTP response fails instead of reporting completed', () async {
    var nativeCalled = false;
    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'saveFileToDownloads') {
        nativeCalled = true;
      }
      return null;
    });

    final truncatedClient = MockClient.streaming((req, _) async {
      return http.StreamedResponse(
        Stream<List<int>>.value(utf8.encode('0123456789')),
        200,
        contentLength: 100,
        headers: const {'content-type': 'application/octet-stream'},
        request: req,
      );
    });

    final result = await executeBrowserDownload(
      request: const BrowserDownloadRequest(url: 'https://example.com/big.apk'),
      httpClient: truncatedClient,
      onProgress: (_, __, ___) {},
    );

    expect(result.status, BrowserDownloadStatus.failed);
    expect(nativeCalled, isFalse);
  });

  test('pause and resume on Android continues from staging .part and exports full bytes',
      () async {
    final fullBytes = utf8.encode('FIRST-HALF-SECOND-HALF-FULL-APK');
    final firstHalf = fullBytes.sublist(0, 11);
    final secondHalf = fullBytes.sublist(11);
    String? capturedRangeHeader;
    List<int>? exportedBytes;
    String? finalSourcePath;

    messenger.setMockMethodCallHandler(browserChannel, (call) async {
      if (call.method == 'saveFileToDownloads') {
        final args = Map<String, dynamic>.from(call.arguments as Map);
        finalSourcePath = args['sourcePath'] as String?;
        exportedBytes = File(finalSourcePath!).readAsBytesSync();
        return <String, Object?>{
          'uri': 'content://media/external/downloads/102',
          'displayName': 'resumed.apk',
          'size': exportedBytes!.length,
        };
      }
      return null;
    });

    final token = BrowserDownloadCancellationToken();
    final pauseClient = MockClient.streaming((req, _) async {
      final controller = StreamController<List<int>>();
      Future<void>.microtask(() async {
        controller.add(firstHalf);
        await Future<void>.delayed(const Duration(milliseconds: 20));
        token.pause();
        await Future<void>.delayed(const Duration(milliseconds: 20));
        controller.add(secondHalf);
        await controller.close();
      });
      return http.StreamedResponse(
        controller.stream,
        200,
        contentLength: fullBytes.length,
        headers: const {
          'content-type': 'application/vnd.android.package-archive',
        },
        request: req,
      );
    });

    final pausedResult = await executeBrowserDownload(
      request: const BrowserDownloadRequest(
        url: 'https://example.com/resumed.apk',
      ),
      cancelToken: token,
      httpClient: pauseClient,
      onProgress: (_, __, ___) {},
    );

    expect(pausedResult.status, BrowserDownloadStatus.paused);
    expect(pausedResult.savedPath, isNotNull);
    expect(File('${pausedResult.savedPath!}.part').existsSync(), isTrue);

    final resumeClient = MockClient.streaming((req, _) async {
      capturedRangeHeader = req.headers['Range'];
      return http.StreamedResponse(
        Stream<List<int>>.value(secondHalf),
        206,
        contentLength: secondHalf.length,
        headers: const {
          'content-type': 'application/vnd.android.package-archive',
        },
        request: req,
      );
    });

    final resumedResult = await executeBrowserDownload(
      request: const BrowserDownloadRequest(
        url: 'https://example.com/resumed.apk',
        suggestedFilename: 'resumed.apk',
      ),
      httpClient: resumeClient,
      resumePath: pausedResult.savedPath,
      onProgress: (_, __, ___) {},
    );

    expect(capturedRangeHeader, 'bytes=${firstHalf.length}-');
    expect(resumedResult.status, BrowserDownloadStatus.completed);
    expect(resumedResult.savedPath, 'content://media/external/downloads/102');
    expect(resumedResult.filename, 'resumed.apk');
    expect(exportedBytes, fullBytes);
    expect(finalSourcePath, isNotNull);
    expect(File(finalSourcePath!).existsSync(), isFalse);
  });
}
