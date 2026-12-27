import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/video/video_cache.dart';
import 'package:opencelst/core/video/video_source_resolver.dart';
import 'package:opencelst/ui/widgets/part_a_video_player.dart';

import 'test_fixtures.dart';

void main() {
  tearDown(() {
    ClientVideoCache.clearMemoryCache();
  });

  group('PartAVideoSource serialization & paper fallback', () {
    test('round-trips bilibili, youtube, and clip_playlist descriptors', () {
      final bili = PartAVideoSource.bilibili(
        bvid: 'BV1MS4y1673R',
        cid: 32035898100,
        page: 1,
        durationMs: 285800,
        window: const VideoSegmentWindow(
          listenStartMs: 18000,
          listenEndMs: 78800,
          recordStartMs: 225000,
          recordEndMs: 285800,
        ),
      );
      final biliBack = PartAVideoSource.fromJson(bili.toJson());
      expect(biliBack.provider, VideoProvider.bilibili);
      expect(biliBack.mode, VideoPlaybackMode.singleStream);
      expect(biliBack.bvid, 'BV1MS4y1673R');
      expect(biliBack.cid, 32035898100);
      expect(biliBack.window?.recordDurationMs, 60800);

      final yt = PartAVideoSource.youtube(youtubeId: 'dQw4w9WgXcQ');
      final ytBack = PartAVideoSource.fromJson(yt.toJson());
      expect(ytBack.provider, VideoProvider.youtube);
      expect(ytBack.mode, VideoPlaybackMode.youtubeEmbed);
      expect(ytBack.embedUrl, contains('youtube-nocookie.com/embed/dQw4w9WgXcQ'));

      final playlist = PartAVideoSource.stockPlaylist(
        clips: const [
          VideoClipSegment(
            url: 'https://storage.coverr.co/s/a.mp4',
            startMs: 0,
            endMs: 8000,
            provider: 'coverr',
          ),
          VideoClipSegment(
            url: 'https://upload.wikimedia.org/b.jpg',
            kind: 'image',
            startMs: 8000,
            endMs: 16000,
            provider: 'wikimedia',
          ),
        ],
        durationMs: 16000,
      );
      expect(playlist.clipAt(3000)?.provider, 'coverr');
      expect(playlist.clipAt(12000)?.isImage, isTrue);
      final plBack = PartAVideoSource.fromJson(playlist.toJson());
      expect(plBack.clips.length, 2);
      expect(plBack.hasAudioTrack, isFalse);

      final pexelsPlaylist = PartAVideoSource.stockPlaylist(
        provider: VideoProvider.pexels,
        clips: const [
          VideoClipSegment(
            url: 'https://cdn.pexels.com/videos/demo/1080p.mp4',
            fallbackUrl: 'https://cdn.pexels.com/videos/demo/720p.mp4',
            startMs: 0,
            endMs: 60000,
            provider: 'pexels',
          ),
        ],
        durationMs: 60000,
      );
      final pexelsBack = PartAVideoSource.fromJson(pexelsPlaylist.toJson());
      expect(pexelsBack.provider, VideoProvider.pexels);
      expect(pexelsBack.mode, VideoPlaybackMode.clipPlaylist);
      expect(pexelsBack.clips.single.startMs, 0);
      expect(pexelsBack.clips.single.endMs, 60000);

      final direct = PartAVideoSource.directUrl(
        url: 'https://api.opencelst.cv/media/papers/2026-A/partA.mp4',
        backupUrls: const ['https://app.opencelst.cv/media/papers/2026-A/partA.mp4'],
        durationMs: 124000,
        cacheKey: 'vps_720p_2026-A_partA',
      );
      final directBack = PartAVideoSource.fromJson(direct.toJson());
      expect(directBack.provider, VideoProvider.directUrl);
      expect(directBack.url, 'https://api.opencelst.cv/media/papers/2026-A/partA.mp4');
      expect(directBack.backupUrls, ['https://app.opencelst.cv/media/papers/2026-A/partA.mp4']);
    });

    test('CelstPaper synthesizes Bilibili PartAVideoSource from legacy fields', () {
      final base = buildTestPaper().toJson();
      final pa = base['partA'] as Map<String, dynamic>;
      pa['sourceBvid'] = 'BV1MS4y1673R';
      pa['sourceCid'] = 32035898100;
      pa['sourcePage'] = 1;
      pa['videoTimeline'] = {
        'listenStartSec': 18.0,
        'listenEndSec': 78.8,
        'recStartSec': 225.0,
        'recEndSec': 285.8,
      };
      final paper = CelstPaper.fromJson(base);
      expect(paper.hasPartAVideo, isTrue);
      final src = paper.effectivePartAVideoSource!;
      expect(src.provider, VideoProvider.bilibili);
      expect(src.bvid, 'BV1MS4y1673R');
      expect(src.cid, 32035898100);
      expect(src.window?.listenEndMs, 78800);
      expect(src.window?.recordStartMs, 225000);
    });
  });

  group('VideoSourceResolver & ClientVideoCache', () {
    test('resolves Bilibili via API and reuses memory TTL cache', () async {
      var callCount = 0;
      final mockClient = MockClient((req) async {
        callCount += 1;
        if (req.url.host == 'api.bilibili.com') {
          return http.Response(
            jsonEncode({
              'code': 0,
              'data': {
                'timelength': 285773,
                'durl': [
                  {
                    'url':
                        'https://upos-sz-mirrorcosov.bilivideo.com/test.mp4?deadline=${(DateTime.now().millisecondsSinceEpoch ~/ 1000) + 3600}',
                    'backup_url': ['https://backup.example.com/test.mp4'],
                  }
                ],
              },
            }),
            200,
          );
        }
        return http.Response('not found', 404);
      });

      final resolver = VideoSourceResolver(
        backendBaseUrl: 'https://api.opencelst.cv',
        httpClient: mockClient,
      );
      final src = PartAVideoSource.bilibili(
        bvid: 'BV1MS4y1673R',
        cid: 32035898100,
      );

      final first = await resolver.resolve(src);
      final second = await resolver.resolve(src);
      expect(first.provider, VideoProvider.bilibili);
      expect(first.uri, contains('bilivideo.com'));
      expect(first.backupUris, ['https://backup.example.com/test.mp4']);
      expect(second.uri, first.uri);
      expect(callCount, 1);
    });

    test('falls back to backend JSON resolver when direct API fails', () async {
      final mockClient = MockClient((req) async {
        if (req.url.host == 'api.bilibili.com') {
          return http.Response('blocked', 412);
        }
        if (req.url.host == 'api.opencelst.cv' &&
            req.url.path == '/api/video/resolve') {
          return http.Response(
            jsonEncode({
              'provider': 'bilibili',
              'mode': 'single_stream',
              'url': 'https://cdn.example.com/resolved.mp4',
              'backupUrls': [],
              'durationMs': 60000,
              'noReferrer': true,
              'httpHeaders': {'Referer': 'https://www.bilibili.com/'},
            }),
            200,
          );
        }
        return http.Response('error', 500);
      });

      final resolver = VideoSourceResolver(
        backendBaseUrl: 'https://api.opencelst.cv',
        httpClient: mockClient,
      );
      final res = await resolver.resolve(
        PartAVideoSource.bilibili(bvid: 'BV1MS4y1673R', cid: 32035898100),
      );
      expect(res.uri, 'https://cdn.example.com/resolved.mp4');
      expect(res.noReferrer, isTrue);
    });

    test('resolves YouTube without caching and clip_playlist preserves order', () async {
      final resolver = VideoSourceResolver(
        httpClient: MockClient((_) async => http.Response('', 500)),
      );
      final yt = await resolver.resolve(
        PartAVideoSource.youtube(youtubeId: 'dQw4w9WgXcQ'),
      );
      expect(yt.mode, VideoPlaybackMode.youtubeEmbed);
      expect(yt.isLocalCache, isFalse);
      expect(yt.embedUrl, contains('enablejsapi=1'));

      final pl = await resolver.resolve(
        PartAVideoSource.stockPlaylist(
          clips: const [
            VideoClipSegment(
              url: 'https://storage.coverr.co/s/1.mp4',
              startMs: 0,
              endMs: 5000,
            ),
            VideoClipSegment(
              url: 'https://storage.coverr.co/s/2.mp4',
              startMs: 5000,
              endMs: 10000,
            ),
          ],
          durationMs: 10000,
        ),
      );
      expect(pl.mode, VideoPlaybackMode.clipPlaylist);
      expect(pl.clips.length, 2);
      expect(pl.hasAudioTrack, isFalse);

      final direct = await resolver.resolve(
        PartAVideoSource.directUrl(
          url: 'https://api.opencelst.cv/media/papers/2026-A/partA.mp4',
          backupUrls: const ['https://app.opencelst.cv/media/papers/2026-A/partA.mp4'],
        ),
      );
      expect(direct.uri, 'https://api.opencelst.cv/media/papers/2026-A/partA.mp4');
      expect(direct.backupUris, ['https://app.opencelst.cv/media/papers/2026-A/partA.mp4']);
    });
  });

  group('Subtitle window alignment', () {
    test('relative position matches cues accurately during segmented playback', () {
      const cues = [
        SubtitleCue(startMs: 0, endMs: 4000, text: 'Line one.'),
        SubtitleCue(startMs: 5200, endMs: 9000, text: 'Line two.'),
      ];
      const recStartMs = 225000;
      expect(SubtitleCue.activeTextAt(cues, 227000 - recStartMs), 'Line one.');
      expect(SubtitleCue.activeTextAt(cues, 229500 - recStartMs), isNull);
      expect(SubtitleCue.activeTextAt(cues, 232000 - recStartMs), 'Line two.');
    });
  });

  group('PartAVideoPlayer.preferredClipUris & AiPaperService preservation', () {
    test('prefers lightweight fallback on Web and HD primary on native', () {
      const clip = ResolvedVideoClip(
        uri: 'https://cdn.coverr.co/videos/demo/1080p.mp4',
        fallbackUri: 'https://cdn.coverr.co/videos/demo/360p.mp4',
        startMs: 0,
        endMs: 8000,
      );
      expect(
        PartAVideoPlayer.preferredClipUris(clip, preferLightweight: true),
        [
          'https://cdn.coverr.co/videos/demo/360p.mp4',
          'https://cdn.coverr.co/videos/demo/1080p.mp4',
        ],
      );
      expect(
        PartAVideoPlayer.preferredClipUris(clip, preferLightweight: false),
        [
          'https://cdn.coverr.co/videos/demo/1080p.mp4',
          'https://cdn.coverr.co/videos/demo/360p.mp4',
        ],
      );

      const dupClip = ResolvedVideoClip(
        uri: 'https://cdn.coverr.co/videos/demo/360p.mp4',
        fallbackUri: 'https://cdn.coverr.co/videos/demo/360p.mp4',
        startMs: 0,
        endMs: 8000,
      );
      expect(
        PartAVideoPlayer.preferredClipUris(dupClip, preferLightweight: true),
        ['https://cdn.coverr.co/videos/demo/360p.mp4'],
      );
    });

    test('AiPaperService preserves videoSource on resolveRelativeVideoUrl', () {
      final base = buildTestPaper().toJson();
      final pa = base['partA'] as Map<String, dynamic>;
      pa['videoUrl'] = '/videos/fallback.mp4';
      pa['sourceBvid'] = 'BV1MS4y1673R';
      pa['sourceCid'] = 32035898100;
      pa['sourcePage'] = 2;
      pa['sourceUrl'] = 'https://www.bilibili.com/video/BV1MS4y1673R?p=2';
      pa['videoTimeline'] = {
        'listenStartSec': 10.0,
        'listenEndSec': 70.0,
        'recStartSec': 120.0,
        'recEndSec': 180.0,
      };
      pa['videoSource'] = {
        'provider': 'coverr',
        'mode': 'clip_playlist',
        'hasAudioTrack': false,
        'durationMs': 60000,
        'clips': [
          {
            'url': 'https://cdn.coverr.co/videos/demo/1080p.mp4',
            'fallbackUrl': 'https://cdn.coverr.co/videos/demo/360p.mp4',
            'kind': 'video',
            'startMs': 0,
            'endMs': 10000,
            'provider': 'coverr',
          }
        ],
      };
      final paper = CelstPaper.fromJson(base);
      final svc = AiPaperService(XfKeyPool());
      final resolved = svc.resolveRelativeVideoUrl(paper, 'https://api.opencelst.cv');
      expect(resolved.partA.videoUrl, 'https://api.opencelst.cv/videos/fallback.mp4');
      expect(resolved.partA.sourceBvid, 'BV1MS4y1673R');
      expect(resolved.partA.sourceCid, 32035898100);
      expect(resolved.partA.sourcePage, 2);
      expect(resolved.partA.sourceUrl, 'https://www.bilibili.com/video/BV1MS4y1673R?p=2');
      expect(resolved.partA.videoTimeline?.recEndSec, 180.0);
      expect(resolved.effectivePartAVideoSource?.mode, VideoPlaybackMode.clipPlaylist);
      expect(resolved.effectivePartAVideoSource?.clips.length, 1);
    });
  });
}
