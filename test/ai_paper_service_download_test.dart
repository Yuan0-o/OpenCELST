import 'dart:convert';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/ai/background_paper_job_manager.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';

import 'test_fixtures.dart';

Uint8List _buildMinimalPaperZip() {
  final archive = Archive();
  final mBytes = utf8.encode(jsonEncode(buildTestPaper().toJson()));
  archive.addFile(ArchiveFile('manifest.json', mBytes.length, mBytes));
  final fakeAudio = Uint8List.fromList(List.filled(16, 1));
  for (final path in [
    'media/partA/audio.mp3',
    'media/partB/dialogue.mp3',
    'media/partB/reply1.mp3',
    'media/partB/reply2.mp3',
    'media/partB/reply3.mp3',
    'media/partB/question1.mp3',
    'media/partB/question2.mp3',
    'media/partB/question3.mp3',
    'media/partB/question4.mp3',
    'media/partB/question5.mp3',
    'media/partC/story.mp3',
  ]) {
    archive.addFile(ArchiveFile(path, fakeAudio.length, fakeAudio));
  }
  return Uint8List.fromList(ZipEncoder().encode(archive));
}

void main() {
  test('appendProxyQueryIfWeb adds proxy=1 only for same-origin download/papers URLs', () {
    final svc = AiPaperService(XfKeyPool());
    final jobDl = Uri.parse('https://api.opencelst.cv/api/generate-paper/jobs/j1/download');
    final papersZip = Uri.parse('https://api.opencelst.cv/papers/celst-ai-1.zip');
    final r2External = Uri.parse('https://download.opencelst.cv/exercises/celst-ai-1.zip');
    final alreadyProxied = Uri.parse(
      'https://api.opencelst.cv/papers/celst-ai-1.zip?proxy=1',
    );

    expect(
      svc
          .appendProxyQueryIfWeb(
            jobDl,
            apiBaseUrl: 'https://api.opencelst.cv',
            forceWebProxy: true,
          )
          .queryParameters['proxy'],
      '1',
    );
    expect(
      svc
          .appendProxyQueryIfWeb(
            papersZip,
            apiBaseUrl: 'https://api.opencelst.cv',
            forceWebProxy: true,
          )
          .queryParameters['proxy'],
      '1',
    );
    expect(
      svc
          .appendProxyQueryIfWeb(
            r2External,
            apiBaseUrl: 'https://api.opencelst.cv',
            forceWebProxy: true,
          )
          .queryParameters
          .containsKey('proxy'),
      isFalse,
    );
    expect(
      svc
          .appendProxyQueryIfWeb(
            papersZip,
            apiBaseUrl: 'https://api.opencelst.cv',
            forceWebProxy: false,
          )
          .queryParameters
          .containsKey('proxy'),
      isFalse,
    );
    expect(
      svc
          .appendProxyQueryIfWeb(
            alreadyProxied,
            apiBaseUrl: 'https://api.opencelst.cv',
            forceWebProxy: true,
          )
          .toString(),
      alreadyProxied.toString(),
    );
  });

  test('downloadFinishedJobPaper retries after 503 and returns paper', () async {
    final zipBytes = _buildMinimalPaperZip();
    var calls = 0;
    final mockClient = MockClient((req) async {
      calls++;
      if (calls == 1) {
        return http.Response('Service Temporarily Unavailable', 503);
      }
      return http.Response.bytes(
        zipBytes,
        200,
        headers: {'content-type': 'application/zip'},
      );
    });

    final svc = AiPaperService(XfKeyPool(), httpClient: mockClient);
    final paper = await svc.downloadFinishedJobPaper(
      'job-503-retry',
      paperId: 'celst-ai-503',
    );

    expect(paper, isNotNull);
    expect(calls, 2);
  });

  test('downloadFinishedJobPaper falls back to /papers/<paperId>.zip and BackgroundPaperJobManager queues ready prompt', () async {
    final zipBytes = _buildMinimalPaperZip();
    final requestedPaths = <String>[];
    final mockClient = MockClient((req) async {
      requestedPaths.add(req.url.path);
      if (req.url.path == '/api/generate-paper/jobs') {
        return http.Response(
          jsonEncode({
            'jobs': [
              {
                'job_id': 'job-fallback',
                'paper_id': 'celst-ai-fallback',
                'section': 'full',
                'difficulty': 'standard',
                'status': 'succeeded',
                'progress': 100,
                'message': '完成',
              },
            ],
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.url.path.endsWith('/download')) {
        return http.Response('busy', 503);
      }
      if (req.url.path == '/papers/celst-ai-fallback.zip') {
        return http.Response.bytes(
          zipBytes,
          200,
          headers: {'content-type': 'application/zip'},
        );
      }
      return http.Response('not found', 404);
    });

    final svc = AiPaperService(XfKeyPool(), httpClient: mockClient);
    final mgr = BackgroundPaperJobManager(
      service: svc,
      systemNotificationOverride: ({
        required String title,
        required String body,
        String? payload,
        String? tag,
      }) async {},
    );
    mgr.trackStartedJob(jobId: 'job-fallback');
    await mgr.syncNow();

    expect(requestedPaths, contains('/papers/celst-ai-fallback.zip'));
    expect(mgr.pendingReadyPrompt, isNotNull);
    expect(mgr.pendingReadyPrompt!.jobId, 'job-fallback');
    expect(mgr.pendingFailurePrompt, isNull);
    mgr.dispose();
  });
}
