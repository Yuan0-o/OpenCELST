import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:http_parser/http_parser.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:web_socket_channel/web_socket_channel.dart';
import 'package:opencelst/core/ai/ai_paper_service.dart';
import 'package:opencelst/core/ai/azure_tts_client.dart';
import 'package:opencelst/core/ai/ai_provider_channel.dart';
import 'package:opencelst/core/ai/edge_tts_client.dart';
import 'package:opencelst/core/ai/openai_compat_client.dart';
import 'package:opencelst/core/app_version.dart';
import 'package:opencelst/core/audio/dual_track_recorder.dart';
import 'package:opencelst/core/audio/pcm_wav_utils.dart';
import 'package:opencelst/core/audio/volume_curve.dart';
import 'package:opencelst/core/auth/account_models.dart';
import 'package:opencelst/core/auth/auth_controller.dart';
import 'package:opencelst/core/auth/xf_key_pool.dart';
import 'package:opencelst/core/fonts/glyph_guard.dart';
import 'package:opencelst/core/history/exam_history_store.dart';
import 'package:opencelst/core/models/celst_paper.dart';
import 'package:opencelst/core/models/exam_result.dart';
import 'package:opencelst/core/papers/paper_repository.dart';
import 'package:opencelst/core/update/update_channel_store.dart';
import 'package:opencelst/core/video/video_source_resolver.dart';
import 'package:opencelst/core/xfyun/celst_evaluator.dart';
import 'package:opencelst/core/xfyun/xf_iat_client.dart';
import 'package:opencelst/core/xfyun/xf_ise_client.dart';
import 'package:opencelst/core/xfyun/xf_signer.dart';
import 'package:opencelst/core/xfyun/xf_spark_grader.dart';
import 'package:opencelst/ui/theme/celst_theme.dart';
import 'package:opencelst/ui/theme/featured_theme.dart';
import 'package:opencelst/ui/theme/theme_controller.dart';

import 'test_fixtures.dart';

void main() {
  group('XfKeyPool failover', () {
    test('fails over automatically on 11200 and 11201', () async {
      final b64 = base64.encode(utf8.encode(jsonEncode([
        {'name': 'A', 'appId': 'appA', 'apiKey': 'kA', 'apiSecret': 'sA'},
        {'name': 'B', 'appId': 'appB', 'apiKey': 'kB', 'apiSecret': 'sB'},
      ])));
      final pool = XfKeyPool(overrideEnvB64: b64, randomizeStart: false);
      expect(pool.keyCount, 2);

      final attempts = <String>[];
      final res = await pool.runWithFailover((cred) async {
        attempts.add(cred.appId);
        if (cred.appId == 'appA') {
          throw XfApiException(11200, 'no license', cred.name);
        }
        return 'ok-${cred.appId}';
      });

      expect(res, 'ok-appB');
      expect(attempts, ['appA', 'appB']);
      expect(pool.activeKeyCount, 1);
    });
  });

  group('PCM/WAV utils & audio loudness', () {
    test('PcmChunkFramer slices exact 1280B frames with remainder', () {
      final framer = PcmChunkFramer();
      final out1 = framer.push(Uint8List(1000));
      expect(out1, isEmpty);
      final out2 = framer.push(Uint8List(2000));
      expect(out2.length, 2);
      expect(out2[0].length, 1280);
      expect(out2[1].length, 1280);
      final rem = framer.flushRemainder();
      expect(rem.length, 440);
    });

    test('wrapPcm16kMonoAsWav and sliceWavBy10msFrames work correctly', () {
      final pcm = Uint8List(32000);
      final wav = wrapPcm16kMonoAsWav(pcm);
      expect(wav.length, 32044);
      final sliced = sliceWavBy10msFrames(wav, 10, 40, padFrames: 0);
      expect(sliced.length, 44 + 30 * 320);
    });

    test('computeRmsLevel responds sensitively to normal phone speech', () {
      final silent = Uint8List(3200);
      expect(computeRmsLevel(silent), lessThan(0.05));

      // -20 dBFS sine wave (~0.1 amplitude) should show clearly on meter
      final speech = Uint8List(3200);
      final bd = ByteData.sublistView(speech);
      for (var i = 0; i < 1600; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 0.1 * 32767).round();
        bd.setInt16(i * 2, s, Endian.little);
      }
      final level = computeRmsLevel(speech);
      expect(level, greaterThan(0.55));
    });

    test('generateBeepWav has high peak amplitude for mobile speakers', () {
      final wav = generateBeepWav();
      final pcm = stripWavHeader(wav);
      final bd = ByteData.sublistView(pcm);
      int peak = 0;
      for (var i = 0; i < pcm.length ~/ 2; i++) {
        final v = bd.getInt16(i * 2, Endian.little).abs();
        if (v > peak) peak = v;
      }
      expect(peak, greaterThan(28000)); // ~0.85+ full scale
    });

    test('applyPcmGain scales samples accurately, mutes at 0, and clamps at 2.0', () {
      final pcm = Uint8List(8);
      final bd = ByteData.sublistView(pcm);
      bd.setInt16(0, 1000, Endian.little);
      bd.setInt16(2, -1000, Endian.little);
      bd.setInt16(4, 25000, Endian.little);
      bd.setInt16(6, -25000, Endian.little);

      final muted = ByteData.sublistView(applyPcmGain(pcm, 0.0));
      expect(muted.getInt16(0, Endian.little), 0);
      expect(muted.getInt16(4, Endian.little), 0);

      final boosted = ByteData.sublistView(applyPcmGain(pcm, 2.0));
      expect(boosted.getInt16(0, Endian.little), 2000);
      expect(boosted.getInt16(2, Endian.little), -2000);
      expect(boosted.getInt16(4, Endian.little), 32767);
      expect(boosted.getInt16(6, Endian.little), -32768);
    });

    test('applyPcmGain scales, mutes, and clamps int16 PCM samples', () {
      final pcm = Uint8List(4);
      final bd = ByteData.sublistView(pcm);
      bd.setInt16(0, 10000, Endian.little);
      bd.setInt16(2, -20000, Endian.little);

      final half = applyPcmGain(pcm, 0.5);
      final halfBd = ByteData.sublistView(half);
      expect(halfBd.getInt16(0, Endian.little), 5000);
      expect(halfBd.getInt16(2, Endian.little), -10000);

      final muted = applyPcmGain(pcm, 0.0);
      final mutedBd = ByteData.sublistView(muted);
      expect(mutedBd.getInt16(0, Endian.little), 0);
      expect(mutedBd.getInt16(2, Endian.little), 0);

      final boosted = applyPcmGain(pcm, 2.0);
      final boostBd = ByteData.sublistView(boosted);
      expect(boostBd.getInt16(0, Endian.little), 20000);
      expect(boostBd.getInt16(2, Endian.little), -32768);
    });
  });

  group('iFlytek ISE formatting & XML parsing', () {
    test('formatEnglishIseText uses [word] for read_word and [content] otherwise', () {
      expect(
        formatEnglishIseText('read_word', 'apple, (fruit)'),
        '\uFEFF[word]\napple',
      );
      expect(
        formatEnglishIseText('read_sentence', 'Hello [Tom]!'),
        '\uFEFF[content]\nHello !',
      );
    });

    test('parseIseXmlResult extracts scores and rejects 乱读', () {
      const normalXml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter accuracy_score="90" fluency_score="88" integrity_score="100"
                total_score="91" is_rejected="false" except_info="0">
    <word content="tea" total_score="92" dp_message="0" beg_pos="0" end_pos="30">
      <phone content="t" dp_message="0"/>
      <phone content="iy" dp_message="0"/>
    </word>
    <word content="history" total_score="54" dp_message="0" beg_pos="30" end_pos="70"/>
  </read_chapter>
</xml_result>
''';
      final r = parseIseXmlResult(normalXml, fullScore: 20);
      expect(r.isRejected, isFalse);
      expect(r.words.length, 2);
      expect(r.words[0].ipaHint, '/tiː/');
      expect(r.score20, greaterThan(15));

      const rejectedXml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter accuracy_score="60" fluency_score="60" integrity_score="60"
                total_score="60" is_rejected="true" except_info="28676"/>
</xml_result>
''';
      final rej = parseIseXmlResult(rejectedXml, fullScore: 20);
      expect(rej.isRejected, isTrue);
      expect(rej.score20, 0);
    });
  });

  group('CELST score conversion', () {
    test('rounds raw 60 score divided by 3 to 20', () {
      expect(ExamRecord.computeGaokaoScore20(54.5), 18);
      expect(ExamRecord.computeGaokaoScore20(56.0), 19);
      expect(ExamRecord.computeGaokaoScore20(60.0), 20);
      expect(ExamRecord.computeGaokaoScore20(0.0), 0);
    });
  });

  group('Phase 2: AI paper parser & batch grading bundle', () {
    test('parseAndValidateAiPaperJson strips brackets and validates counts', () {
      final raw = jsonEncode({
        'manifest': {
          'id': 'ai-test-1',
          'title': 'AI 模拟卷',
          'partA': {
            'text': 'Hello world (pause) [note].',
            'modelAudio': 'wrong.mp3',
          },
          'partB': {
            'scenarioZh': '场景',
            'dialogueAudio': 'wrong.mp3',
            'threeQuestions': List.generate(
              3,
              (i) => {'promptZh': 'Q${i + 1}?', 'computerReplyTranscript': 'Ans'},
            ),
            'fiveAnswers': List.generate(
              5,
              (i) => {'questionEn': 'What is ${i + 1}?'},
            ),
          },
          'partC': {
            'storyHintZh': '梗概',
            'keywords': [
              {'en': 'one', 'zh': '一'},
              {'en': 'two', 'zh': '二'},
            ],
            'storyTranscript': 'Story (smile) here.',
            'keyPoints': ['pt1'],
          },
        },
      });
      final paper = AiPaperService.parseAndValidateAiPaperJson(
        '```json\n$raw\n```',
        fallbackId: 'fallback',
        topic: '测试',
      );
      expect(paper.partA.text, 'Hello world .');
      expect(paper.partA.modelAudio, 'media/partA/audio.mp3');
      expect(paper.partB.dialogueAudio, 'media/partB/dialogue.mp3');
      expect(paper.partB.dialoguePlayCount, 1);
      expect(paper.partB.threeQuestions.length, 3);
      expect(paper.partB.threeQuestions[2].computerReplyAudio, 'media/partB/reply3.mp3');
      expect(paper.partB.fiveAnswers.length, 5);
      expect(paper.partB.fiveAnswers[4].questionAudio, 'media/partB/question5.mp3');
      expect(paper.partC.storyAudio, 'media/partC/story.mp3');
      expect(paper.partC.storyTranscript, 'Story here.');
    });

    test('evaluateFullExamBatch reports progress for all items and keeps bundle', () async {
      final paper = buildTestPaper();
      final empty = RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
        durationMs: 0,
      );
      final bundle = ExamRecordingBundle(
        partAAudio: empty,
        partBItems: [
          RecordedOpenItem(
            label: '三问 第 1 题',
            taskType: '角色扮演-提问',
            prompt: 'Q1',
            keyPoints: ['when'],
            fullScore: 2,
            referenceAnswer: 'When?',
            audio: empty,
          ),
        ],
        partCItem: RecordedOpenItem(
          label: 'Part C 故事复述',
          taskType: '故事复述',
          prompt: 'Hint',
          keyPoints: ['k1'],
          fullScore: 24,
          referenceAnswer: 'Ref',
          audio: empty,
        ),
      );

      final seen = <int>[];
      final evaluator = CelstEvaluator(XfKeyPool());
      final record = await evaluator.evaluateFullExamBatch(
        paper: paper,
        bundle: bundle,
        candidateNo: '20260001',
        elapsedMs: 1200,
        onProgress: (done, total, _) => seen.add(done),
      );
      expect(record.recordingBundle, isNotNull);
      expect(record.partBQuestions.length, 1);
      expect(seen.last, bundle.totalItems);
    });

    test('ExamDifficulty and OpenAI-compatible AI config work correctly', () async {
      expect(RegExp(r'^\d+\.\d+\.\d+$').hasMatch(kAppVersion), isTrue);
      expect(ExamDifficulty.values.length, 4);
      expect(ExamDifficulty.basic.code, 'basic');
      expect(ExamDifficulty.basic.label, '基础入门');
      expect(ExamDifficulty.standard.code, 'standard');
      expect(ExamDifficulty.standard.label, '标准实战');
      expect(ExamDifficulty.advanced.code, 'advanced');
      expect(ExamDifficulty.advanced.label, '进阶突破');
      expect(ExamDifficulty.challenge.code, 'challenge');
      expect(ExamDifficulty.challenge.label, '极限挑战');
      expect(ExamDifficulty.challenge.promptInstruction, contains('极限挑战'));
      for (final d in ExamDifficulty.values) {
        expect(d.label, isNot(contains('高考')));
        expect(d.description, isNot(contains('高考')));
        expect(d.promptInstruction, isNot(contains('高考')));
      }

      const cfg = AiPaperConfig(
        llmBaseUrl: 'https://api.deepseek.com/v1',
        llmApiKey: 'sk-test-123',
        llmModel: 'deepseek-chat',
      );
      expect(cfg.hasOpenAiCompat, isTrue);
      expect(cfg.effectiveLlmModel, 'deepseek-chat');

      final svc = AiPaperService(XfKeyPool());
      await svc.saveConfig(cfg);
      expect(svc.hasAnyEngine, isTrue);
      expect(svc.activeEngineSummary, contains('deepseek-chat'));
    });

    test('AzureTtsClient escapes XML and builds single & dialogue SSML', () {
      expect(
        AzureTtsClient.escapeXml('A & B <C> "D" \'E\''),
        'A &amp; B &lt;C&gt; &quot;D&quot; &apos;E&apos;',
      );
      final single = AzureTtsClient.buildSingleVoiceSsml(
        'Tom & Jerry',
        voice: AzureTtsClient.voiceMale,
      );
      expect(single, contains('en-GB-RyanNeural'));
      expect(single, contains('Tom &amp; Jerry'));

      final dialogue = AzureTtsClient.buildDialogueSsml([
        {'speaker': 'F', 'text': 'Hi Tom!'},
        {'speaker': 'M', 'text': 'Hello Li Hua!'},
      ]);
      expect(dialogue, contains('en-GB-SoniaNeural'));
      expect(dialogue, contains('en-GB-RyanNeural'));
      expect(dialogue, contains('<break time="350ms"/>'));
      expect(dialogue, contains('Hi Tom!'));
      expect(dialogue, contains('Hello Li Hua!'));
    });

    test('SubtitleCue activeTextAt hides text during pauses & zip loads video/partA.mp4', () {
      const cues = [
        SubtitleCue(startMs: 0, endMs: 4200, text: 'First sentence.'),
        SubtitleCue(startMs: 5800, endMs: 9500, text: 'Second sentence.'),
      ];
      expect(SubtitleCue.activeTextAt(cues, 1500), 'First sentence.');
      expect(SubtitleCue.activeTextAt(cues, 4900), isNull);
      expect(SubtitleCue.activeTextAt(cues, 7000), 'Second sentence.');

      expect(buildTestPaper().partA.burnedInSubtitles, isFalse);
      expect(buildTestPaper().partC.recordSec, 120);

      final demoJson = buildTestPaper().toJson();
      (demoJson['partA'] as Map<String, dynamic>)['videoAsset'] = 'media/partA/video.mp4';
      (demoJson['partA'] as Map<String, dynamic>)['videoUrl'] = '/videos/demo_partA.mp4';
      (demoJson['partA'] as Map<String, dynamic>)['burnedInSubtitles'] = true;
      (demoJson['partA'] as Map<String, dynamic>)['subtitles'] =
          cues.map((e) => e.toJson()).toList();

      final archive = Archive();
      final mBytes = utf8.encode(jsonEncode(demoJson));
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
      final fakeMp4 = Uint8List.fromList([0, 0, 0, 24, 102, 116, 121, 112]);
      archive.addFile(ArchiveFile('media/partA/video.mp4', fakeMp4.length, fakeMp4));
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final imported = PaperRepository.importFromZipBytes(zipBytes, fileName: 'demo.zip');
      expect(imported.hasPartAVideo, isTrue);
      expect(imported.partAVideoBytes, fakeMp4);
      expect(imported.partA.videoUrl, '/videos/demo_partA.mp4');
      expect(imported.partA.burnedInSubtitles, isTrue);
      expect(imported.partA.toJson()['burnedInSubtitles'], isTrue);
      expect(imported.partA.subtitles.length, 2);
    });

    test('PaperRepository parses SRT and strictly validates ZIP packages', () {
      const srt = '''
1
00:00:00,000 --> 00:00:03,500
Hello everyone.

2
00:00:04,200 --> 00:00:08,100
Welcome to the park.
''';
      final cues = PaperRepository.parseSrt(srt);
      expect(cues.length, 2);
      expect(cues[0].startMs, 0);
      expect(cues[0].endMs, 3500);
      expect(cues[1].text, 'Welcome to the park.');

      // Non-ZIP bytes & non-.zip extension rejected
      expect(
        () => PaperRepository.importFromZipBytes(
          Uint8List.fromList([1, 2, 3, 4]),
          fileName: 'paper.json',
        ),
        throwsA(isA<FormatException>()),
      );
      expect(
        () => PaperRepository.importFromZipBytes(
          Uint8List.fromList([1, 2, 3, 4]),
          fileName: 'paper.zip',
        ),
        throwsA(isA<FormatException>()),
      );

      // Missing audio file rejected
      Archive buildCompleteArchive({
        String? dropPath,
        void Function(Map<String, dynamic>)? mutate,
      }) {
        final j = buildTestPaper().toJson();
        mutate?.call(j);
        final a = Archive();
        final mb = utf8.encode(jsonEncode(j));
        a.addFile(ArchiveFile('manifest.json', mb.length, mb));
        final fake = Uint8List.fromList(List.filled(16, 1));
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
          if (path == dropPath) continue;
          a.addFile(ArchiveFile(path, fake.length, fake));
        }
        return a;
      }

      final missingAudioZip = Uint8List.fromList(
        ZipEncoder().encode(buildCompleteArchive(dropPath: 'media/partB/question1.mp3')),
      );
      expect(
        () => PaperRepository.importFromZipBytes(missingAudioZip, fileName: 'bad.zip'),
        throwsA(isA<FormatException>()),
      );

      final missingPromptZip = Uint8List.fromList(
        ZipEncoder().encode(buildCompleteArchive(mutate: (j) {
          (j['partB'] as Map<String, dynamic>)['scenarioZh'] = '';
        })),
      );
      expect(
        () => PaperRepository.importFromZipBytes(missingPromptZip, fileName: 'bad.zip'),
        throwsA(isA<FormatException>()),
      );

      final wrongThreeQZip = Uint8List.fromList(
        ZipEncoder().encode(buildCompleteArchive(mutate: (j) {
          final pb = j['partB'] as Map<String, dynamic>;
          pb['threeQuestions'] = (pb['threeQuestions'] as List).take(2).toList();
        })),
      );
      expect(
        () => PaperRepository.importFromZipBytes(wrongThreeQZip, fileName: 'bad.zip'),
        throwsA(isA<FormatException>()),
      );

      // SRT auto-binds when manifest has no subtitles
      final srtArchive = buildCompleteArchive();
      final srtBytes = utf8.encode(srt);
      srtArchive.addFile(ArchiveFile('media/partA/subtitles.srt', srtBytes.length, srtBytes));
      final srtZip = Uint8List.fromList(ZipEncoder().encode(srtArchive));
      final withSrt = PaperRepository.importFromZipBytes(srtZip, fileName: 'srt.zip');
      expect(withSrt.partA.subtitles.length, 2);

      // Extensionless REST download URLs (e.g. /api/exercises/{id}/download)
      final validZip = Uint8List.fromList(ZipEncoder().encode(buildCompleteArchive()));
      final fromDisposition = PaperRepository.importDownloadedPaperBytes(
        validZip,
        url: 'https://api.opencelst.cv/api/exercises/online-2026-12-29-15-105/download',
        headers: const {
          'content-disposition': 'attachment; filename="online-2026-12-29-15-105.zip"',
        },
      );
      expect(fromDisposition.id, isNotEmpty);

      final fromMagicBytes = PaperRepository.importDownloadedPaperBytes(
        validZip,
        url: 'https://api.opencelst.cv/api/exercises/online-2026-12-29-15-105/download',
      );
      expect(fromMagicBytes.id, isNotEmpty);

      final fromZipUrl = PaperRepository.importDownloadedPaperBytes(
        validZip,
        url: 'https://api.opencelst.cv/api/exercises/online-2026-12-29-15-105/download.zip',
      );
      expect(fromZipUrl.id, isNotEmpty);

      expect(
        () => PaperRepository.importDownloadedPaperBytes(
          Uint8List.fromList([1, 2, 3, 4]),
          url: 'https://api.opencelst.cv/api/exercises/bad/download',
        ),
        throwsA(isA<FormatException>()),
      );
    });

    test('Random topic & boosted recorder gain curve work as expected', () async {
      TestWidgetsFlutterBinding.ensureInitialized();
      expect(AiPaperService.pickRandomTopic().trim(), isNotEmpty);
      final rec = DualTrackRecorder();
      rec.recordVolume = 0.0;
      expect(rec.gain, 0.0);
      rec.recordVolume = 1.0;
      expect(rec.gain, greaterThan(3.5));
      await rec.dispose();
    });

    test('PartAVideoTimeline, Bilibili metadata, and OnlinePaperEntry parse cleanly', () {
      const tl = PartAVideoTimeline(
        listenStartSec: 18.0,
        listenEndSec: 78.8,
        recStartSec: 225.0,
        recEndSec: 285.8,
      );
      final tlJson = tl.toJson();
      final tl2 = PartAVideoTimeline.fromJson(tlJson);
      expect(tl2.listenStartSec, 18.0);
      expect(tl2.listenEndSec, 78.8);
      expect(tl2.recStartSec, 225.0);
      expect(tl2.recEndSec, 285.8);

      final paperJson = buildTestPaper().toJson();
      final pa = paperJson['partA'] as Map<String, dynamic>;
      pa['sourceBvid'] = 'BV1MS4y1673R';
      pa['sourcePage'] = 1;
      pa['sourceUrl'] = 'https://www.bilibili.com/video/BV1MS4y1673R?p=1';
      pa['videoTimeline'] = tlJson;
      pa['subtitles'] = [
        {'startMs': 0, 'endMs': 2500, 'text': 'Line one.'},
      ];
      final parsed = CelstPaper.fromJson(paperJson);
      expect(parsed.partA.sourceBvid, 'BV1MS4y1673R');
      expect(parsed.partA.sourcePage, 1);
      expect(parsed.partA.sourceUrl, contains('BV1MS4y1673R'));
      expect(parsed.partA.videoTimeline?.recEndSec, 285.8);
      expect(parsed.hasPartASubtitleTimeline, isTrue);

      final roundTrip = parsed.toJson()['partA'] as Map<String, dynamic>;
      expect(roundTrip['sourceBvid'], 'BV1MS4y1673R');
      expect(roundTrip['videoTimeline'], tlJson);

      final entry = OnlinePaperEntry.fromJson({
        'id': 'gaokao-2025-A',
        'title': '2025年广东高考真题 A卷 · 拍摄鱼尾照片',
        'url': 'papers/real/gaokao-2025-A.zip',
        'topic': '拍摄鱼尾照片',
        'category': 'real',
        'year': 2025,
        'hasPartAVideo': true,
      });
      expect(entry.category, 'real');
      expect(entry.year, 2025);
      expect(entry.hasPartAVideo, isTrue);

      final idxFile = File('papers/index.json');
      expect(idxFile.existsSync(), isTrue);
      final idxList = jsonDecode(idxFile.readAsStringSync()) as List<dynamic>;
      final entries = idxList
          .map((e) => OnlinePaperEntry.fromJson(e as Map<String, dynamic>))
          .toList();
      final realCount = entries.where((e) => e.category == 'real').length;
      final aiCount = entries.where((e) => e.category == 'ai').length;
      expect(realCount, 48);
      expect(aiCount, 0);
      expect(entries.every((e) => e.id.isNotEmpty && e.title.isNotEmpty && e.url.isNotEmpty), isTrue);
      expect(entries.every((e) => e.isRealExam && e.assetPath != null && e.year != null), isTrue);
    });

    test('XfKeyPool handles multiline base64, single object JSON, and snake_case keys', () {
      final raw = jsonEncode({
        'name': 'Single',
        'app_id': 'app123',
        'api_key': 'key123',
        'api_secret': 'sec123',
      });
      final b64 = base64.encode(utf8.encode(raw));
      final multiline = '${b64.substring(0, 12)}\n  ${b64.substring(12)}\n';
      final pool = XfKeyPool(overrideEnvB64: multiline, randomizeStart: false);
      expect(pool.keyCount, 1);
      expect(pool.allKeys.first.appId, 'app123');
      expect(pool.allKeys.first.apiKey, 'key123');
      expect(pool.allKeys.first.apiSecret, 'sec123');
    });

    test('parseIseXmlResult reads nested rec_paper scored node from real iFlytek XML', () {
      const nestedXml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter lan="en" type="study" version="7,0,0,1024">
    <rec_paper>
      <read_chapter accuracy_score="88" fluency_score="84" integrity_score="96"
                    total_score="89" is_rejected="false" except_info="0">
        <sentence content="hello world">
          <word content="hello" total_score="90" dp_message="0" beg_pos="5" end_pos="40"/>
          <word content="world" total_score="82" dp_message="0" beg_pos="42" end_pos="80"/>
        </sentence>
      </read_chapter>
    </rec_paper>
  </read_chapter>
</xml_result>
''';
      final res = parseIseXmlResult(nestedXml, fullScore: 20);
      expect(res.isRejected, isFalse);
      expect(res.accuracy, 88);
      expect(res.fluency, 84);
      expect(res.integrity, 96);
      expect(res.score20, greaterThan(16));
      expect(res.words.length, 2);
    });

    test('CelstPaper parses real-exam remote Part B/C segment metadata', () {
      final file = File('papers/real/2025-A.json');
      expect(file.existsSync(), isTrue);
      final json = jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
      final paper = CelstPaper.fromJson(json);
      expect(paper.id, '2025-A');
      expect(paper.hasPartAVideo, isTrue);
      expect(paper.effectivePartAVideoSource?.provider, VideoProvider.directUrl);
      expect(
        paper.effectivePartAVideoSource?.url,
        startsWith('https://api.opencelst.cv/media/papers/2025-A/partA.mp4'),
      );
      expect(
        paper.effectivePartAVideoSource?.backupUrls,
        contains('https://app.opencelst.cv/media/papers/2025-A/partA.mp4'),
      );
      expect(paper.partA.sourceBvid, isNull);
      expect(paper.partB.audioUrls.length, 2);
      expect(paper.partB.dialoguePlayCount, 1);
      expect(paper.partB.threeQuestions.length, 3);
      expect(paper.partB.threeQuestions.first.replyEndSec, greaterThan(90));
      expect(paper.partB.fiveAnswers.length, 5);
      expect(paper.partB.fiveAnswers.first.questionEndSec, greaterThan(350));
      expect(paper.partC.audioUrls.length, 2);
      expect(paper.partC.keywords.length, 5);
      expect(paper.partC.firstPlayEndSec, greaterThan(90));
      expect(paper.partC.secondPlayStartSec, greaterThan(95));
    });

    test('PaperRepository accepts query-string zip URLs and cleans SRT cues', () {
      const messySrt = '''
1
00:00:01,250 --> 00:00:04,500 align:center
{\\an8}<i>Good morning</i>, everyone!

2
00:05.500 --> 00:09.000
<b>Welcome</b> aboard.
''';
      final cues = PaperRepository.parseSrt(messySrt);
      expect(cues.length, 2);
      expect(cues[0].startMs, 1250);
      expect(cues[0].endMs, 4500);
      expect(cues[0].text, 'Good morning, everyone!');
      expect(cues[1].startMs, 5500);
      expect(cues[1].endMs, 9000);
      expect(cues[1].text, 'Welcome aboard.');

      final demoJson = buildTestPaper().toJson();
      final archive = Archive();
      final mb = utf8.encode(jsonEncode(demoJson));
      archive.addFile(ArchiveFile('manifest.json', mb.length, mb));
      final fake = Uint8List.fromList(List.filled(16, 1));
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
        archive.addFile(ArchiveFile(path, fake.length, fake));
      }
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final imported = PaperRepository.importFromZipBytes(
        zipBytes,
        fileName: 'https://cdn.example.com/papers/demo.zip?v=2&token=abc',
      );
      expect(imported.id, 'test-fixture-paper');

      expect(
        () => PaperRepository.importFromZipBytes(
          zipBytes,
          fileName: 'https://cdn.example.com/papers/demo.json?ext=.zip',
        ),
        throwsA(isA<FormatException>()),
      );
    });

    test('AiPaperService dialogue parsing and AzureTtsClient blank line filtering', () {
      final camel = AiPaperService.extractDialogueLines(jsonEncode({
        'dialogueLines': [
          {'speaker': 'M', 'text': 'Hello!'},
          {'speaker': 'F', 'text': 'Hi there!'},
        ],
      }));
      expect(camel.length, 2);
      expect(camel[0]['speaker'], 'M');

      final parsed = AiPaperService.parseDialogueTranscript('''
M: Welcome to the library.
F: Thank you! Where can I borrow books?
Man: On the second floor.
Woman：Got it, thanks.
''');
      expect(parsed.length, 4);
      expect(parsed.map((e) => e['speaker']).toList(), ['M', 'F', 'M', 'F']);
      expect(parsed[0]['text'], 'Welcome to the library.');
      expect(parsed[3]['text'], 'Got it, thanks.');

      final ssml = AzureTtsClient.buildDialogueSsml([
        {'speaker': 'F', 'text': 'First line.'},
        {'speaker': 'M', 'text': '   '},
      ]);
      expect(ssml, contains('First line.'));
      expect(ssml, isNot(contains('<break time="350ms"/>')));
    });

    test('bundled 48 real papers load cleanly and legacy sample papers are excluded', () async {
      TestWidgetsFlutterBinding.ensureInitialized();
      const deprecatedIds = {
        'celst-demo-01',
        'celst-ai-001',
        'celst-ai-002',
        'celst-ai-003',
      };

      final bundledIdxFile = File('assets/papers/index.json');
      expect(bundledIdxFile.existsSync(), isTrue);
      final rawList = jsonDecode(bundledIdxFile.readAsStringSync()) as List<dynamic>;
      expect(rawList.length, 48);

      final allIds = <String>{};
      final allYears = <int>{};
      for (final rawEntry in rawList) {
        final entry = OnlinePaperEntry.fromJson(rawEntry as Map<String, dynamic>);
        allIds.add(entry.id);
        if (entry.year != null) allYears.add(entry.year!);
        expect(deprecatedIds.contains(entry.id), isFalse);
        expect(entry.title.contains('内置示范'), isFalse);
        expect(entry.assetPath, isNotNull);
        final assetFile = File(entry.assetPath!);
        expect(assetFile.existsSync(), isTrue, reason: 'Missing ${entry.assetPath}');
        final parsed = CelstPaper.fromJson(
          jsonDecode(assetFile.readAsStringSync()) as Map<String, dynamic>,
        );
        expect(parsed.id, entry.id);
        expect(parsed.partA.text.trim(), isNotEmpty);
        expect(parsed.effectivePartAVideoSource?.provider, VideoProvider.directUrl);
        expect(parsed.partA.sourceBvid, isNull);
        expect(parsed.partB.threeQuestions.length, 3);
        expect(parsed.partB.fiveAnswers.length, 5);
        expect((parsed.partC.storyTranscript ?? '').trim(), isNotEmpty);
      }
      expect(allYears, equals({for (var y = 2016; y <= 2026; y++) y}));
      for (final id in ['2020-A', '2020-B', '2020-C', '2020-D', '2020-E', '2026-A', '2026-B', '2026-C', '2026-D', '2018-E']) {
        expect(allIds.contains(id), isTrue, reason: 'Missing paper $id');
      }

      final papersDir = Directory('papers');
      expect(papersDir.existsSync(), isTrue);
      final legacyFiles = papersDir
          .listSync(recursive: true)
          .whereType<File>()
          .where((f) {
            final name = f.uri.pathSegments.last;
            return (name.startsWith('celst-ai-') && name.endsWith('.zip')) ||
                name.startsWith('celst-demo-');
          })
          .toList();
      expect(legacyFiles, isEmpty);

      final repo = PaperRepository();
      final catalog = await repo.fetchOnlineCatalog();
      expect(catalog.length, 48);
      expect(catalog.first.id, '2026-A');
      expect(catalog.every((e) => !deprecatedIds.contains(e.id)), isTrue);

      final loadedPaper = await repo.downloadOnlinePaper(catalog.first);
      expect(loadedPaper.id, '2026-A');
      expect(loadedPaper.title, '2026年广东高考英语听说考试 A卷');
    });

    test('perceptual volume curve is monotonic and dB-linear across slider steps', () async {
      TestWidgetsFlutterBinding.ensureInitialized();
      expect(perceptualGain(0.0), 0.0);
      expect(perceptualGain(1.0), 1.0);
      expect(perceptualPlaybackGain(0.0), 0.0);
      expect(perceptualPlaybackGain(1.0), 1.0);
      expect(perceptualRecordGain(0.0), 0.0);
      expect(perceptualRecordGain(1.0), 4.0);
      expect(perceptualMpvVolume(0.0), 0.0);
      expect(perceptualMpvVolume(1.0), inInclusiveRange(100.0, 130.0));

      double prev = -1.0;
      for (var i = 0; i <= 10; i++) {
        final v = i / 10.0;
        final g = perceptualGain(v);
        expect(g, greaterThan(prev));
        prev = g;
      }

      // Check dB uniformity between adjacent 10% steps from 0.4 to 1.0
      final stepDbs = <double>[];
      for (var i = 4; i < 10; i++) {
        final g1 = perceptualGain(i / 10.0);
        final g2 = perceptualGain((i + 1) / 10.0);
        stepDbs.add(20.0 * log(g2 / g1) / ln10);
      }
      final minDb = stepDbs.reduce(min);
      final maxDb = stepDbs.reduce(max);
      expect(maxDb - minDb, lessThanOrEqualTo(1.0));
      expect(minDb, greaterThan(3.0));
      expect(maxDb, lessThan(5.0));

      final rec = DualTrackRecorder();
      rec.recordVolume = 0.0;
      expect(rec.gain, 0.0);
      rec.recordVolume = 0.5;
      expect(rec.gain, lessThan(1.0));
      rec.recordVolume = 0.85;
      expect(rec.gain, greaterThan(1.5));
      rec.recordVolume = 1.0;
      expect(rec.gain, closeTo(4.0, 0.001));
      await rec.dispose();
    });

    test('Part A resolved duration adapts to video timeline, window, durationMs, and subtitles', () {
      // (a) test fixture paper defaults to ~60s
      expect(buildTestPaper().resolvedPartAListenSec, 60);
      expect(buildTestPaper().resolvedPartARecordSec, 60);

      // (b) real paper 2025-A.json matches its transcoded Part A videoTimeline
      final file = File('papers/real/2025-A.json');
      final realPaper = CelstPaper.fromJson(
        jsonDecode(file.readAsStringSync()) as Map<String, dynamic>,
      );
      final tl = realPaper.partA.videoTimeline!;
      expect(realPaper.resolvedPartAListenSec, (tl.listenEndSec - tl.listenStartSec).ceil());
      expect(realPaper.resolvedPartARecordSec, (tl.recEndSec - tl.recStartSec).ceil());
      expect(realPaper.resolvedPartAListenSec, inInclusiveRange(55, 72));
      expect(realPaper.resolvedPartARecordSec, inInclusiveRange(55, 72));

      // (c) v2 videoSource.window without legacy videoTimeline
      final v2Json = buildTestPaper().toJson();
      final v2Pa = v2Json['partA'] as Map<String, dynamic>;
      v2Pa.remove('videoTimeline');
      v2Pa['recordSec'] = 50;
      v2Pa['videoSource'] = {
        'provider': 'bilibili',
        'mode': 'single_stream',
        'hasAudioTrack': true,
        'bvid': 'BV1TEST',
        'page': 1,
        'window': {
          'listenStartMs': 10000,
          'listenEndMs': 73500,
          'recordStartMs': 120000,
          'recordEndMs': 184200,
        },
      };
      final v2Paper = CelstPaper.fromJson(v2Json);
      expect(v2Paper.effectivePartAListenStartSec, 10.0);
      expect(v2Paper.effectivePartAListenEndSec, 73.5);
      expect(v2Paper.resolvedPartAListenSec, 64);
      expect(v2Paper.resolvedPartARecordSec, 65);

      // (d) videoSource.durationMs fallback (no window)
      final durJson = buildTestPaper().toJson();
      final durPa = durJson['partA'] as Map<String, dynamic>;
      durPa['recordSec'] = 45;
      durPa['videoSource'] = {
        'provider': 'coverr',
        'mode': 'clip_playlist',
        'hasAudioTrack': false,
        'durationMs': 64500,
        'clips': const [],
      };
      final durPaper = CelstPaper.fromJson(durJson);
      expect(durPaper.resolvedPartAListenSec, 65);
      expect(durPaper.resolvedPartARecordSec, 65);

      // (e) subtitles-only fallback
      final subJson = buildTestPaper().toJson();
      final subPa = subJson['partA'] as Map<String, dynamic>;
      subPa['recordSec'] = 45;
      subPa['subtitles'] = [
        {'startMs': 0, 'endMs': 28000, 'text': 'First part.'},
        {'startMs': 29000, 'endMs': 62200, 'text': 'Second part.'},
      ];
      final subPaper = CelstPaper.fromJson(subJson);
      expect(subPaper.resolvedPartAListenSec, 63);
      expect(subPaper.resolvedPartARecordSec, 63);
    });

    test('ISE 28689/28709 descriptions and protocol frame fields match xfyun spec', () {
      final desc28689 = describeExceptInfo(28689);
      expect(desc28689, contains('28689'));
      expect(desc28689, contains('音频输入'));
      expect(desc28689, isNot(equals('异常代码 28689')));

      final desc28709 = describeExceptInfo(28709);
      expect(desc28709, contains('28709'));
      expect(desc28709, contains('信噪比'));

      final startFrame = jsonDecode(
        buildIseStartFrame(appId: 'app1', category: 'read_chapter', text: 'Hello.'),
      ) as Map<String, dynamic>;
      expect((startFrame['data'] as Map<String, dynamic>)['status'], 0);
      expect((startFrame['data'] as Map<String, dynamic>)['data'], '');

      final audioFrame = jsonDecode(
        buildIseAudioFrame(1, 1, [1, 2, 3, 4]),
      ) as Map<String, dynamic>;
      final data = audioFrame['data'] as Map<String, dynamic>;
      expect(data['status'], 1);
      expect(data['data_type'], 1);
      expect(data['encoding'], 'raw');
      expect(data['data'], base64.encode([1, 2, 3, 4]));
    });

    test('PCM peak, silence detection, trim, and normalization behave accurately', () {
      final silent = Uint8List(32000); // 1s zeros
      expect(computePcmPeak(silent), 0);
      expect(isPcmEffectivelySilent(silent), isTrue);
      expect(trimPcmSilence(silent).length, silent.length);
      expect(computePcmPeak(normalizePcmForSpeechEval(silent)), 0);

      // 1s silence + 0.6s quiet speech (amp 1000) + 1s silence = 2.6s (83200B)
      final padded = Uint8List(83200);
      final bd = ByteData.sublistView(padded);
      for (var i = 16000; i < 25600; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 1000).round();
        bd.setInt16(i * 2, s, Endian.little);
      }
      expect(isPcmEffectivelySilent(padded), isFalse);
      final trimmed = trimPcmSilence(padded);
      // 0.6s active + 0.25s left + 0.25s right = ~1.1s (35200B)
      expect(trimmed.length, lessThan(padded.length));
      expect(trimmed.length, greaterThanOrEqualTo(32000));
      expect(trimmed.length, lessThanOrEqualTo(40000));

      final normalized = normalizePcmForSpeechEval(padded);
      expect(computePcmPeak(normalized), greaterThan(5000));

      // Clipping signal should be attenuated toward targetPeak (~22000)
      final clipping = Uint8List(32000);
      final clipBd = ByteData.sublistView(clipping);
      for (var i = 0; i < 16000; i++) {
        clipBd.setInt16(i * 2, i.isEven ? 32700 : -32700, Endian.little);
      }
      final attenuated = normalizePcmForSpeechEval(clipping, trimSilence: false);
      expect(computePcmPeak(attenuated), lessThan(26000));
    });

    test('buildCelstOpenRubricPrompt uses relaxed CELST Part B rules', () {
      final askPrompt = buildCelstOpenRubricPrompt(
        taskType: '角色扮演-提问',
        prompt: '你是怎么有这个想法的？',
        studentTranscript: 'How did you come up with this idea',
        keyPoints: const ['how', 'you', 'come', 'idea', 'led', 'occur'],
        fullScore: 2.0,
        referenceAnswer: 'How did you come up with this idea? / What led you to this idea?',
      );
      expect(askPrompt, contains('绝不要求全部命中'));
      expect(askPrompt, contains('等价问法'));
      expect(askPrompt, contains('2.0'));

      final ansPrompt = buildCelstOpenRubricPrompt(
        taskType: '角色扮演-盲听回答',
        prompt: 'How long has Tom been taking photos of fishtails?',
        studentTranscript: 'For two years',
        keyPoints: const ["he's", 'taking', 'photos', 'fishtails', 'years'],
        fullScore: 2.0,
        referenceAnswer: "He's been taking photos of fishtails for 2 years. / For 2 years.",
      );
      expect(ansPrompt, contains('简短回答'));
      expect(ansPrompt, contains('绝不要求全部命中'));
      expect(ansPrompt, contains('同样满分'));
    });

    test('CelstEvaluator returns real 0 error (never demo score) for silent audio when keys exist', () async {
      final b64 = base64.encode(utf8.encode(jsonEncode([
        {'name': 'T', 'appId': 'appT', 'apiKey': 'kT', 'apiSecret': 'sT'},
      ])));
      final evaluator = CelstEvaluator(XfKeyPool(overrideEnvB64: b64));
      final paper = buildTestPaper();
      final silentAudio = RecordedAudio(
        pcmBytes: Uint8List(3200),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(3200)),
        durationMs: 100,
      );

      final pa = await evaluator.evaluatePartA(partA: paper.partA, audio: silentAudio);
      expect(pa.score20, 0.0);
      expect(pa.exceptInfo, 28689);
      expect(pa.hasError, isTrue);

      final pb = await evaluator.evaluateOpenQuestion(
        label: '五答 第 1 题',
        taskType: '角色扮演-盲听回答',
        prompt: 'Who invited Tom?',
        keyPoints: const ['friend'],
        fullScore: 2.0,
        referenceAnswer: 'A friend of his.',
        audio: silentAudio,
      );
      expect(pb.score, 0.0);
      expect(pb.hasError, isTrue);
      expect(pb.transcript, isEmpty);

      final pc = await evaluator.evaluateOpenQuestion(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'Hint',
        keyPoints: const ['k1'],
        fullScore: 24.0,
        referenceAnswer: 'Ref',
        audio: silentAudio,
      );
      expect(pc.score, 0.0);
      expect(pc.hasError, isTrue);
    });

    test('hasAudibleSpeech rejects empty, silence, noise floor, and brief clicks', () {
      expect(hasAudibleSpeech(Uint8List(0)), isFalse);
      expect(hasAudibleSpeech(Uint8List(2000)), isFalse); // <100ms
      expect(hasAudibleSpeech(Uint8List(64000)), isFalse); // 2s digital silence

      // 2s low-amplitude noise floor (<=60 int16)
      final noise = Uint8List(64000);
      final noiseBd = ByteData.sublistView(noise);
      for (var i = 0; i < 32000; i++) {
        noiseBd.setInt16(i * 2, i.isEven ? 60 : -60, Endian.little);
      }
      expect(hasAudibleSpeech(noise), isFalse);

      // Single 20ms click spike (640B) inside 2s silence
      final click = Uint8List(64000);
      final clickBd = ByteData.sublistView(click);
      for (var i = 1000; i < 1320; i++) {
        clickBd.setInt16(i * 2, (i.isEven ? 15000 : -15000), Endian.little);
      }
      expect(hasAudibleSpeech(click), isFalse);

      // Quiet 300ms sine wave (amp 600, ~ -35 dBFS) should pass
      final quietSpeech = Uint8List(32000);
      final qBd = ByteData.sublistView(quietSpeech);
      for (var i = 0; i < 4800; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 600).round();
        qBd.setInt16(i * 2, s, Endian.little);
      }
      expect(hasAudibleSpeech(quietSpeech), isTrue);

      // Normal speech (-20 dBFS, amp ~3276) should pass
      final normalSpeech = Uint8List(32000);
      final nBd = ByteData.sublistView(normalSpeech);
      for (var i = 0; i < 4800; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 3276).round();
        nBd.setInt16(i * 2, s, Endian.little);
      }
      expect(hasAudibleSpeech(normalSpeech), isTrue);
    });

    test('parseIseXmlResult zeroes scores and words for except_info 28689 and 28673', () {
      for (final code in const [28689, 28673]) {
        final xml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter accuracy_score="70" fluency_score="65" integrity_score="80"
                total_score="72" is_rejected="false" except_info="$code">
    <word content="hello" total_score="70" dp_message="0" beg_pos="0" end_pos="30"/>
  </read_chapter>
</xml_result>
''';
        final r = parseIseXmlResult(xml, fullScore: 20);
        expect(r.score20, 0.0, reason: 'code=$code');
        expect(r.accuracy, 0.0, reason: 'code=$code');
        expect(r.fluency, 0.0, reason: 'code=$code');
        expect(r.integrity, 0.0, reason: 'code=$code');
        expect(r.isRejected, isTrue, reason: 'code=$code');
        expect(r.words, isEmpty, reason: 'code=$code');
        expect(r.statusNote, contains('未检测到朗读'), reason: 'code=$code');
        expect(r.statusNote, contains('0 分'), reason: 'code=$code');
      }
    });

    test('CelstEvaluator scores 0 with honest error when unconfigured or audio silent', () async {
      final paper = buildTestPaper();
      final emptyAudio = RecordedAudio(
        pcmBytes: Uint8List(0),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(0)),
        durationMs: 0,
      );
      final silentAudio = RecordedAudio(
        pcmBytes: Uint8List(64000),
        wavBytes: wrapPcm16kMonoAsWav(Uint8List(64000)),
        durationMs: 2000,
      );
      final clickPcm = Uint8List(64000);
      final clickBd = ByteData.sublistView(clickPcm);
      for (var i = 1000; i < 1320; i++) {
        clickBd.setInt16(i * 2, i.isEven ? 15000 : -15000, Endian.little);
      }
      final clickAudio = RecordedAudio(
        pcmBytes: clickPcm,
        wavBytes: wrapPcm16kMonoAsWav(clickPcm),
        durationMs: 2000,
      );

      final unconfiguredEvaluator = CelstEvaluator(XfKeyPool());
      for (final audio in [emptyAudio, silentAudio, clickAudio]) {
        final pa = await unconfiguredEvaluator.evaluatePartA(partA: paper.partA, audio: audio);
        expect(pa.score20, 0.0);
        expect(pa.isRejected, isTrue);
        expect(pa.exceptInfo, 28689);
        expect(pa.hasError, isTrue);
        expect(pa.words, isEmpty);
        expect(pa.statusNote, contains('未检测到朗读'));

        final pb = await unconfiguredEvaluator.evaluateOpenQuestion(
          label: '五答 第 1 题',
          taskType: '角色扮演-盲听回答',
          prompt: 'Who invited Tom?',
          keyPoints: const ['friend'],
          fullScore: 2.0,
          referenceAnswer: 'A friend of his.',
          audio: audio,
        );
        expect(pb.score, 0.0);
        expect(pb.hasError, isTrue);
        expect(pb.transcript, isEmpty);
        expect(pb.feedback, contains('未检测到朗读'));

        final pc = await unconfiguredEvaluator.evaluateOpenQuestion(
          label: 'Part C 故事复述',
          taskType: '故事复述',
          prompt: 'Hint',
          keyPoints: const ['k1'],
          fullScore: 24.0,
          referenceAnswer: 'Ref',
          audio: audio,
        );
        expect(pc.score, 0.0);
        expect(pc.hasError, isTrue);
        expect(pc.transcript, isEmpty);
        expect(pc.feedback, contains('未检测到朗读'));
      }

      // Audible audio without backend or keys returns 0 + hasError (never fake score)
      final audiblePcm = Uint8List(32000);
      final aBd = ByteData.sublistView(audiblePcm);
      for (var i = 0; i < 4800; i++) {
        aBd.setInt16(i * 2, (sin(2 * pi * 440 * i / 16000) * 3276).round(), Endian.little);
      }
      final audibleAudio = RecordedAudio(
        pcmBytes: audiblePcm,
        wavBytes: wrapPcm16kMonoAsWav(audiblePcm),
        durationMs: 1000,
      );
      final unconfA = await unconfiguredEvaluator.evaluatePartA(partA: paper.partA, audio: audibleAudio);
      expect(unconfA.score20, 0.0);
      expect(unconfA.hasError, isTrue);
      expect(unconfA.words, isEmpty);
      expect(unconfA.recordingWav, isNotNull);

      final unconfOpen = await unconfiguredEvaluator.evaluateOpenQuestion(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'Hint',
        keyPoints: const ['k1'],
        fullScore: 24.0,
        referenceAnswer: 'Ref',
        audio: audibleAudio,
      );
      expect(unconfOpen.score, 0.0);
      expect(unconfOpen.hasError, isTrue);
      expect(unconfOpen.transcript, isEmpty);
      expect(unconfOpen.recordingWav, isNotNull);

      // Keyed mode with single-click noise floor must also score 0 without hitting network
      final b64 = base64.encode(utf8.encode(jsonEncode([
        {'name': 'T', 'appId': 'appT', 'apiKey': 'kT', 'apiSecret': 'sT'},
      ])));
      final keyedEvaluator = CelstEvaluator(XfKeyPool(overrideEnvB64: b64));
      final kpa = await keyedEvaluator.evaluatePartA(partA: paper.partA, audio: clickAudio);
      expect(kpa.score20, 0.0);
      expect(kpa.exceptInfo, 28689);
      expect(kpa.hasError, isTrue);

      final kpc = await keyedEvaluator.evaluateOpenQuestion(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'Hint',
        keyPoints: const ['k1'],
        fullScore: 24.0,
        referenceAnswer: 'Ref',
        audio: clickAudio,
      );
      expect(kpc.score, 0.0);
      expect(kpc.hasError, isTrue);
    });

    test('LLM graders return 0 immediately for empty/whitespace/punctuation-only transcripts', () async {
      final spark = XfSparkGrader();
      const openAi = OpenAiCompatClient(
        baseUrl: 'https://invalid.example.com/v1',
        apiKey: 'dummy',
      );

      for (final transcript in const ['', '   ', '...']) {
        final sRes = await spark.gradeOpenAnswer(
          taskType: '故事复述',
          prompt: 'Hint',
          studentTranscript: transcript,
          keyPoints: const ['k1'],
          fullScore: 24.0,
        );
        expect(sRes.score, 0.0);
        expect(sRes.keyPointsHit, isEmpty);
        expect(sRes.feedback, contains('未检测到朗读'));

        final oRes = await openAi.gradeOpenAnswer(
          taskType: '故事复述',
          prompt: 'Hint',
          studentTranscript: transcript,
          keyPoints: const ['k1'],
          fullScore: 24.0,
        );
        expect(oRes.score, 0.0);
        expect(oRes.keyPointsHit, isEmpty);
      }
    });

    test('XfSparkGrader uses Spark-X2.6-4B Xingchen MaaS HTTP endpoint and strips think tags', () async {
      final defaultGrader = XfSparkGrader();
      expect(defaultGrader.baseUrl, 'https://maas-api.cn-huabei-1.xf-yun.com/v2');
      expect(defaultGrader.model, 'spark-x2.6-4b');
      expect(
        defaultGrader.buildEndpointUri().toString(),
        'https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions',
      );

      final payload = defaultGrader.buildRequestPayload(prompt: 'grade me');
      expect(payload['model'], 'spark-x2.6-4b');
      expect(payload['stream'], isFalse);
      expect(payload['enable_thinking'], isFalse);

      late http.Request capturedReq;
      final mockClient = MockClient((req) async {
        capturedReq = req;
        return http.Response(
          jsonEncode({
            'choices': [
              {
                'message': {
                  'content':
                      '<think>{"score": 0} reasoning note</think>\n```json\n{"score": 18.7, "hit": ["k1"], "missed": ["k2"], "feedback": "语法较好"}\n```',
                },
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });

      final grader = XfSparkGrader(
        apiKey: 'ak-test-key',
        httpClient: mockClient,
      );
      expect(grader.isConfigured, isTrue);

      final result = await grader.gradeOpenAnswer(
        taskType: '故事复述',
        prompt: 'Hint',
        studentTranscript: 'Tom helped his friend yesterday.',
        keyPoints: const ['k1', 'k2'],
        fullScore: 24.0,
      );

      expect(
        capturedReq.url.toString(),
        'https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions',
      );
      expect(capturedReq.headers['Authorization'], 'Bearer ak-test-key');
      final sentBody = jsonDecode(capturedReq.body) as Map<String, dynamic>;
      expect(sentBody['model'], 'spark-x2.6-4b');
      expect(sentBody['stream'], isFalse);
      expect(sentBody['enable_thinking'], isFalse);
      expect(result.score, 18.5);
      expect(result.keyPointsHit, const ['k1']);
      expect(result.keyPointsMissed, const ['k2']);
      expect(result.feedback, '语法较好');
    });

    test('AiPaperConfig and AiPaperService recognize Spark-X2.6-4B configuration', () async {
      const cfg = AiPaperConfig(sparkApiKey: 'ak-test-key');
      expect(cfg.hasSpark, isTrue);
      expect(cfg.effectiveSparkBaseUrl, 'https://maas-api.cn-huabei-1.xf-yun.com/v2');
      expect(cfg.effectiveSparkModel, 'spark-x2.6-4b');

      final svc = AiPaperService(XfKeyPool());
      await svc.saveConfig(cfg);
      expect(svc.hasAnyEngine, isTrue);
      expect(svc.activeEngineSummary, contains('spark-x2.6-4b'));
    });

    test('AiProviderRegistry routes paperGeneration, openGrading, and assistant capabilities', () {
      const genOnly = OpenAiCompatClient(
        id: 'gen-only',
        baseUrl: 'https://gen.example.com/v1',
        apiKey: 'sk-gen',
        model: 'gen-model',
        capabilities: {AiCapability.paperGeneration},
      );
      const gradeOnly = OpenAiCompatClient(
        id: 'grade-only',
        baseUrl: 'https://grade.example.com/v1',
        apiKey: 'sk-grade',
        model: 'grade-model',
        capabilities: {AiCapability.openGrading},
        gradingWeight: 0.6,
      );
      const assistantOnly = OpenAiCompatClient(
        id: 'assistant-only',
        baseUrl: 'https://assist.example.com/v1',
        apiKey: 'sk-assist',
        model: 'assist-model',
        capabilities: {AiCapability.assistant},
      );
      const unconfigured = OpenAiCompatClient(
        id: 'empty',
        baseUrl: 'https://empty.example.com/v1',
        apiKey: '',
      );

      final registry = AiProviderRegistry([
        unconfigured,
        genOnly,
        gradeOnly,
        assistantOnly,
      ]);

      expect(registry.primaryFor(AiCapability.paperGeneration)?.id, 'gen-only');
      expect(registry.allFor(AiCapability.openGrading).map((p) => p.id), ['grade-only']);
      expect(registry.primaryFor(AiCapability.assistant)?.id, 'assistant-only');
    });

    test('CelstEvaluator uses backend proxy -> Spark -> extensible OpenAI-compat channel', () async {
      // 1) Both Spark and optional OpenAI-compat configured -> Spark-X2.6-4B wins.
      var openAiCalls = 0;
      late http.Request sparkReq;
      final sparkOk = MockClient((req) async {
        sparkReq = req;
        return http.Response(
          jsonEncode({
            'choices': [
              {
                'message': {
                  'content':
                      '<think>check rubric</think>{"score": 1.6, "hit": ["idea"], "missed": ["tense"], "feedback": "Spark 判分"}',
                },
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final openAiUnused = MockClient((req) async {
        openAiCalls += 1;
        return http.Response('{}', 500);
      });
      final sparkFirstEval = CelstEvaluator(
        XfKeyPool(),
        openAiClientProvider: () => OpenAiCompatClient(
          baseUrl: 'https://compat.example.com/v1',
          apiKey: 'sk-test-key',
          model: 'deepseek-chat',
          httpClient: openAiUnused,
        ),
        sparkGraderProvider: () => XfSparkGrader(
          apiKey: 'ak-test-key',
          httpClient: sparkOk,
        ),
      );
      final sparkRes = await sparkFirstEval.gradeOpenTranscript(
        taskType: '角色扮演-提问',
        prompt: '你是怎么有这个想法的？',
        studentTranscript: 'How did you get this idea?',
        keyPoints: const ['idea', 'tense'],
        fullScore: 2.0,
        referenceAnswer: 'How did you get this idea?',
      );
      expect(
        sparkReq.url.toString(),
        'https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions',
      );
      expect(sparkReq.headers['Authorization'], 'Bearer ak-test-key');
      final sparkBody = jsonDecode(sparkReq.body) as Map<String, dynamic>;
      expect(sparkBody['model'], 'spark-x2.6-4b');
      expect(sparkBody['enable_thinking'], isFalse);
      expect(sparkRes.score, 1.5);
      expect(sparkRes.keyPointsHit, const ['idea']);
      expect(sparkRes.keyPointsMissed, const ['tense']);
      expect(sparkRes.feedback, 'Spark 判分');
      expect(openAiCalls, 0);

      // 2) Spark returns 429 quota error -> falls back to optional OpenAI-compat channel.
      final spark429 = MockClient((req) async {
        return http.Response(
          jsonEncode({
            'error': {'status': 'RESOURCE_EXHAUSTED', 'message': 'quota exceeded'},
          }),
          429,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final openAiOk = MockClient((req) async {
        expect(req.url.host, 'compat.example.com');
        return http.Response(
          jsonEncode({
            'choices': [
              {
                'message': {
                  'content':
                      '{"score": 2.0, "hit": ["idea"], "missed": [], "feedback": "扩展通道判分"}',
                },
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final fallbackEval = CelstEvaluator(
        XfKeyPool(),
        openAiClientProvider: () => OpenAiCompatClient(
          baseUrl: 'https://compat.example.com/v1',
          apiKey: 'sk-test-key',
          model: 'deepseek-chat',
          httpClient: openAiOk,
        ),
        sparkGraderProvider: () => XfSparkGrader(
          apiKey: 'ak-test-key',
          httpClient: spark429,
        ),
      );
      final openAiFallbackRes = await fallbackEval.gradeOpenTranscript(
        taskType: '角色扮演-提问',
        prompt: '你是怎么有这个想法的？',
        studentTranscript: 'How you get this idea?',
        keyPoints: const ['idea'],
        fullScore: 2.0,
        referenceAnswer: 'How did you get this idea?',
      );
      expect(openAiFallbackRes.score, 2.0);
      expect(openAiFallbackRes.feedback, '扩展通道判分');

      // 3) Backend /api/grade-open configured -> uses backend proxy first.
      late http.Request backendReq;
      final backendOk = MockClient((req) async {
        backendReq = req;
        return http.Response(
          jsonEncode({
            'score': 18.4,
            'hit': ['k1'],
            'missed': ['k2'],
            'feedback': '后端代理判分',
            'provider': 'spark:spark-x2.6-4b',
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final failClient = MockClient((req) async => http.Response('cors', 502));
      final backendEval = CelstEvaluator(
        XfKeyPool(),
        openAiClientProvider: () => OpenAiCompatClient(
          baseUrl: 'https://compat.example.com/v1',
          apiKey: 'sk-test-key',
          httpClient: failClient,
        ),
        sparkGraderProvider: () => XfSparkGrader(
          apiKey: 'ak-test-key',
          httpClient: failClient,
        ),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv/',
        backendTokenProvider: () => 'proxy-tok',
        httpClient: backendOk,
      );
      final backendRes = await backendEval.gradeOpenTranscript(
        taskType: '故事复述',
        prompt: 'Hint',
        studentTranscript: 'Tom went to the park yesterday.',
        keyPoints: const ['k1', 'k2'],
        fullScore: 24.0,
      );
      expect(backendReq.url.toString(), 'https://api.opencelst.cv/api/grade-open');
      expect(backendReq.headers['X-Access-Token'], 'proxy-tok');
      expect(backendRes.score, 18.5);
      expect(backendRes.keyPointsHit, const ['k1']);
      expect(backendRes.keyPointsMissed, const ['k2']);
      expect(backendRes.feedback, '后端代理判分');
    });

    test('AiPaperService uses Spark-X2.6-4B single pipeline and supports extensible providers', () async {
      final paperJson = jsonEncode({
        'id': 'paper-fixture-1',
        'title': 'AI 模拟卷 · 测试主题',
        'partA': {
          'title': 'Part A Reading Aloud',
          'fullScore': 20,
          'modelAudio': 'audio/partA.mp3',
          'text': 'Nature reveals quiet wisdom when we pause and observe closely.',
          'prepareSec': 60,
          'recordSec': 58,
        },
        'partB': {
          'title': 'Part B Role Play',
          'fullScore': 16,
          'scenarioZh': '测试场景',
          'dialogueAudio': 'audio/partB_dialogue.mp3',
          'threeQuestions': List.generate(
            3,
            (i) => {
              'promptZh': '问题${i + 1}',
              'computerReplyAudio': 'audio/partB_reply${i + 1}.mp3',
              'computerReplyTranscript': 'This is reply ${i + 1}.',
            },
          ),
          'fiveAnswers': List.generate(
            5,
            (i) => {
              'questionAudio': 'audio/partB_q${i + 1}.mp3',
              'questionEn': 'Question ${i + 1}?',
              'references': ['Answer ${i + 1}.'],
            },
          ),
        },
        'partC': {
          'title': 'Part C Retelling',
          'fullScore': 24,
          'storyHintZh': '测试梗概',
          'keywords': [
            {'en': 'park', 'zh': '公园'},
          ],
          'storyAudio': 'audio/partC_story.mp3',
          'storyTranscript': 'Tom visited a quiet park yesterday and helped a neighbor.',
          'keyPoints': ['visited park'],
          'recordSec': 120,
        },
      });

      const cfg = AiPaperConfig(sparkApiKey: 'ak-test-key');

      // 1) Spark configured alongside extra provider -> Spark-X2.6-4B wins (max_tokens: 8192).
      var extraCalls = 0;
      late http.Request sparkReq;
      final sparkOk = MockClient((req) async {
        sparkReq = req;
        return http.Response(
          jsonEncode({
            'choices': [
              {
                'message': {
                  'content': '<think>plan paper</think>\n```json\n$paperJson\n```',
                },
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final extraUnused = OpenAiCompatClient(
        id: 'future-ai',
        baseUrl: 'https://future.example.com/v1',
        apiKey: 'sk-future',
        httpClient: MockClient((req) async {
          extraCalls += 1;
          return http.Response('{}', 500);
        }),
      );
      final sparkFirstSvc = AiPaperService(
        XfKeyPool(),
        extraProvidersFactory: () => [extraUnused],
        sparkGraderFactory: (c) => XfSparkGrader(
          apiKey: c.sparkApiKey,
          baseUrl: c.effectiveSparkBaseUrl,
          model: c.effectiveSparkModel,
          httpClient: sparkOk,
        ),
      );
      await sparkFirstSvc.saveConfig(cfg);
      final sparkPaper = await sparkFirstSvc.generatePaper(topic: '测试主题');
      expect(
        sparkReq.url.toString(),
        'https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions',
      );
      expect(sparkReq.headers['Authorization'], 'Bearer ak-test-key');
      final sparkBody = jsonDecode(sparkReq.body) as Map<String, dynamic>;
      expect(sparkBody['model'], 'spark-x2.6-4b');
      expect(sparkBody['max_tokens'], 8192);
      expect(sparkBody['enable_thinking'], isFalse);
      expect(sparkPaper.partB.threeQuestions.length, 3);
      expect(sparkPaper.partB.fiveAnswers.length, 5);
      expect(sparkPaper.partC.storyTranscript, contains('Tom visited'));
      expect(extraCalls, 0);

      // 2) Spark returns 429 quota error -> falls back to extensible provider channel.
      var extraCalledOnFallback = false;
      final spark429 = MockClient((req) async {
        return http.Response(
          jsonEncode({
            'error': {'message': 'quota exceeded'},
          }),
          429,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      final extraOk = OpenAiCompatClient(
        id: 'future-ai',
        baseUrl: 'https://future.example.com/v1',
        apiKey: 'sk-future',
        httpClient: MockClient((req) async {
          extraCalledOnFallback = true;
          expect(req.url.host, 'future.example.com');
          return http.Response(
            jsonEncode({
              'choices': [
                {
                  'message': {'content': paperJson},
                },
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }),
      );
      final fallbackSvc = AiPaperService(
        XfKeyPool(),
        extraProvidersFactory: () => [extraOk],
        sparkGraderFactory: (c) => XfSparkGrader(
          apiKey: c.sparkApiKey,
          baseUrl: c.effectiveSparkBaseUrl,
          model: c.effectiveSparkModel,
          httpClient: spark429,
        ),
      );
      await fallbackSvc.saveConfig(cfg);
      final extraPaper = await fallbackSvc.generatePaper(topic: '测试主题');
      expect(extraCalledOnFallback, isTrue);
      expect(extraPaper.partB.threeQuestions.length, 3);
      expect(extraPaper.partB.fiveAnswers.length, 5);
    });

    test('trimPcmSilenceWithOffset & normalizePcmWithOffset preserve leading trim frames', () {
      // 1.0s silence (32000B) + 0.6s speech (19200B) + 1.0s silence (32000B)
      final padded = Uint8List(83200);
      final bd = ByteData.sublistView(padded);
      for (var i = 16000; i < 25600; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 1500).round();
        bd.setInt16(i * 2, s, Endian.little);
      }
      final trimmed = trimPcmSilenceWithOffset(padded);
      // firstActive=32000B (1000ms), padMs=250ms (8000B) -> start=24000B = 75 frames
      expect(trimmed.leadingTrimFrames, 75);
      expect(trimmed.bytes.length, lessThan(padded.length));

      final normUntrimmed = normalizePcmWithOffset(padded, trimSilence: false);
      expect(normUntrimmed.leadingTrimFrames, 0);
      expect(normUntrimmed.bytes.length, padded.length);

      final normTrimmed = normalizePcmWithOffset(padded, trimSilence: true);
      expect(normTrimmed.leadingTrimFrames, 75);
    });

    test('parseIseXmlResult calibrates score, applies frameOffset, and skips dp_message=32', () {
      expect(
        calibratePartAScore100(accuracy: 0, fluency: 0, integrity: 0, rawTotal: 0),
        0.0,
      );
      expect(
        calibratePartAScore100(accuracy: 100, fluency: 100, integrity: 100, rawTotal: 100),
        closeTo(100.0, 0.001),
      );
      final cal90 = calibratePartAScore100(
        accuracy: 90,
        fluency: 88,
        integrity: 100,
        rawTotal: 91,
      );
      expect(cal90, lessThan(90.9));
      expect(cal90, greaterThan(85.0));

      const xml = '''
<?xml version="1.0" encoding="UTF-8"?>
<xml_result>
  <read_chapter lan="en">
    <rec_paper>
      <read_chapter accuracy_score="90" fluency_score="88" integrity_score="100"
                    total_score="91" is_rejected="false" except_info="0">
        <sentence>
          <word content="draws" total_score="78" dp_message="0" beg_pos="0" end_pos="0">
            <syll beg_pos="20" end_pos="55">
              <phone content="d" beg_pos="20" end_pos="28" dp_message="0"/>
              <phone content="r" beg_pos="28" end_pos="55" dp_message="0"/>
            </syll>
          </word>
          <word content="extra" total_score="0" dp_message="32" beg_pos="60" end_pos="80"/>
        </sentence>
      </read_chapter>
    </rec_paper>
  </read_chapter>
</xml_result>
''';
      final parsed = parseIseXmlResult(xml, fullScore: 20, frameOffset: 75);
      expect(parsed.words.length, 1);
      expect(parsed.words.first.word, 'draws');
      expect(parsed.words.first.begPosFrames, 95); // 20 + 75
      expect(parsed.words.first.endPosFrames, 130); // 55 + 75
      expect(parsed.score20, 17.5);
    });

    test('CelstEvaluator falls back to backend proxy when keyPool is empty', () async {
      final seenPaths = <String>[];
      var sparkCalled = false;
      final proxyClient = MockClient((req) async {
        seenPaths.add(req.url.path);
        expect(req.headers['X-Access-Token'], 'proxy-tok');
        if (req.url.path == '/api/xf/ise') {
          return http.Response(
            jsonEncode({
              'xml': '''
<xml_result>
  <read_chapter accuracy_score="90" fluency_score="88" integrity_score="100"
                total_score="91" is_rejected="false" except_info="0">
    <word content="hello" total_score="90" dp_message="0" beg_pos="10" end_pos="40"/>
  </read_chapter>
</xml_result>'''
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/xf/iat') {
          return http.Response(
            jsonEncode({'transcript': 'For two years.'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/grade-open') {
          return http.Response(
            jsonEncode({
              'score': 2.0,
              'hit': ['two years'],
              'missed': [],
              'feedback': '代理评分通过',
              'provider': 'spark:spark-x2.6-4b',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('unexpected', 404);
      });

      final evaluator = CelstEvaluator(
        XfKeyPool(overrideEnvB64: ''),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv/',
        backendTokenProvider: () => 'proxy-tok',
        sparkGraderProvider: () => XfSparkGrader(
          apiKey: 'unused-spark',
          httpClient: MockClient((_) async {
            sparkCalled = true;
            return http.Response('{}', 500);
          }),
        ),
        httpClient: proxyClient,
      );

      final speechPcm = Uint8List(32000);
      final sbd = ByteData.sublistView(speechPcm);
      for (var i = 0; i < 8000; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 5000).round();
        sbd.setInt16(i * 2, s, Endian.little);
      }
      final audio = RecordedAudio(
        pcmBytes: speechPcm,
        wavBytes: wrapPcm16kMonoAsWav(speechPcm),
        durationMs: 1000,
      );

      final pa = await evaluator.evaluatePartA(partA: buildTestPaper().partA, audio: audio);
      expect(pa.hasError, isFalse);
      expect(pa.score20, 17.5);
      expect(pa.words.single.begPosFrames, 10);

      final pb = await evaluator.evaluateOpenQuestion(
        label: '五答 第 1 题',
        taskType: '角色扮演-盲听回答',
        prompt: 'How long?',
        keyPoints: const ['two years'],
        fullScore: 2.0,
        referenceAnswer: 'For two years.',
        audio: audio,
      );
      expect(pb.hasError, isFalse);
      expect(pb.transcript, 'For two years.');
      expect(pb.score, 2.0);
      expect(pb.feedback, '代理评分通过');

      expect(seenPaths, ['/api/xf/ise', '/api/xf/iat', '/api/grade-open']);
      expect(sparkCalled, isFalse);
    });

    test('CelstEvaluator prioritizes VPS proxy before direct ISE and IAT even when keys are present', () async {
      final prevOverrides = HttpOverrides.current;
      HttpOverrides.global = null;
      var wsHitCount = 0;
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      final serverSub = server.listen((req) async {
        wsHitCount += 1;
        final ws = await WebSocketTransformer.upgrade(req);
        if (req.uri.path == '/v2/open-ise') {
          ws.listen((msg) {
            final obj = jsonDecode(msg.toString()) as Map<String, dynamic>;
            final data = obj['data'] as Map<String, dynamic>?;
            if (data != null && data['status'] == 2) {
              const xml = '''
<xml_result>
  <read_chapter accuracy_score="92" fluency_score="90" integrity_score="100"
                total_score="93" is_rejected="false" except_info="0">
    <word content="hello" total_score="92" dp_message="0" beg_pos="5" end_pos="25"/>
  </read_chapter>
</xml_result>''';
              ws.add(jsonEncode({
                'code': 0,
                'data': {
                  'status': 2,
                  'data': base64.encode(utf8.encode(xml)),
                },
              }));
            }
          });
        } else {
          ws.listen((msg) {
            final obj = jsonDecode(msg.toString()) as Map<String, dynamic>;
            final data = obj['data'] as Map<String, dynamic>?;
            if (data != null && data['status'] == 2) {
              ws.add(jsonEncode({
                'code': 0,
                'data': {
                  'status': 2,
                  'result': {
                    'ws': [
                      {
                        'cw': [
                          {'w': 'Direct fallback works.'}
                        ]
                      }
                    ],
                  },
                },
              }));
            }
          });
        }
      });

      try {
        final seenHttpPaths = <String>[];
        var failProxy = false;
        final proxyClient = MockClient((req) async {
          seenHttpPaths.add(req.url.path);
          if (failProxy) {
            return http.Response('upstream down', 503);
          }
          if (req.url.path == '/api/xf/ise') {
            return http.Response(
              jsonEncode({
                'xml': '''
<xml_result>
  <read_chapter accuracy_score="90" fluency_score="88" integrity_score="100"
                total_score="91" is_rejected="false" except_info="0">
    <word content="hello" total_score="90" dp_message="0" beg_pos="5" end_pos="25"/>
  </read_chapter>
</xml_result>'''
              }),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (req.url.path == '/api/xf/iat') {
            return http.Response(
              jsonEncode({'transcript': 'Proxy speech works.'}),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (req.url.path == '/api/grade-open') {
            return http.Response(
              jsonEncode({
                'score': 2.0,
                'hit': ['proxy'],
                'missed': [],
                'feedback': '代理优先通过',
                'provider': 'spark:spark-x2.6-4b',
              }),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response('unexpected proxy call', 500);
        });

        final pool = XfKeyPool(
          overrideEnvB64: '',
          randomizeStart: false,
          extraKeys: const [
            XfCredential(
              name: 'direct1',
              appId: '12345678',
              apiKey: '0123456789abcdef0123456789abcdef',
              apiSecret: 'YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4',
            ),
          ],
        );

        WebSocketChannel loopbackFactory(Uri uri) => WebSocketChannel.connect(
              uri.replace(scheme: 'ws', host: '127.0.0.1', port: server.port),
            );

        final evaluator = CelstEvaluator(
          pool,
          backendBaseUrlProvider: () => 'https://api.opencelst.cv',
          backendTokenProvider: () => 'proxy-tok',
          httpClient: proxyClient,
          retryDelayProvider: (_, __) => Duration.zero,
          iseClient: XfIseClient(channelFactory: loopbackFactory),
          iatClient: XfIatClient(channelFactory: loopbackFactory),
        );

        final speechPcm = Uint8List(32000);
        final sbd = ByteData.sublistView(speechPcm);
        for (var i = 0; i < 8000; i++) {
          final s = (sin(2 * pi * 440 * i / 16000) * 5000).round();
          sbd.setInt16(i * 2, s, Endian.little);
        }
        final audio = RecordedAudio(
          pcmBytes: speechPcm,
          wavBytes: wrapPcm16kMonoAsWav(speechPcm),
          durationMs: 1000,
        );

        // 1) Normal case: VPS proxy is called FIRST; local direct WS is never touched.
        final pa = await evaluator.evaluatePartA(partA: buildTestPaper().partA, audio: audio);
        expect(pa.hasError, isFalse);
        expect(pa.score20, greaterThan(15));

        final pb = await evaluator.evaluateOpenQuestion(
          label: '五答 第 1 题',
          taskType: '角色扮演-盲听回答',
          prompt: 'How did it go?',
          keyPoints: const ['proxy'],
          fullScore: 2.0,
          referenceAnswer: 'Proxy speech works.',
          audio: audio,
        );
        expect(pb.hasError, isFalse);
        expect(pb.transcript, 'Proxy speech works.');
        expect(pb.score, 2.0);
        expect(seenHttpPaths, ['/api/xf/ise', '/api/xf/iat', '/api/grade-open']);
        expect(wsHitCount, 0);

        // 2) Fallback case: when VPS proxy fails and local keys exist, direct WS recovers.
        failProxy = true;
        final paFb = await evaluator.evaluatePartA(partA: buildTestPaper().partA, audio: audio);
        expect(paFb.hasError, isFalse);
        expect(paFb.score20, greaterThan(15));
        expect(wsHitCount, 1);
      } finally {
        await serverSub.cancel();
        await server.close(force: true);
        HttpOverrides.global = prevOverrides;
      }
    });

    test('CelstEvaluator retries HTTP 429 honoring Retry-After and fails cleanly when exhausted', () async {
      final attempts = <String, int>{};
      final recordedSuggested = <Duration>[];
      var always429 = false;

      final client = MockClient((req) async {
        final path = req.url.path;
        final count = (attempts[path] ?? 0) + 1;
        attempts[path] = count;
        if (always429 || count == 1) {
          return http.Response(
            jsonEncode({'detail': '队列繁忙'}),
            429,
            headers: const {
              'content-type': 'application/json; charset=utf-8',
              'retry-after': '3',
            },
          );
        }
        if (path == '/api/xf/ise') {
          return http.Response(
            jsonEncode({
              'xml': '''
<xml_result>
  <read_chapter accuracy_score="90" fluency_score="90" integrity_score="100"
                total_score="91" is_rejected="false" except_info="0">
    <word content="hello" total_score="90" dp_message="0" beg_pos="1" end_pos="20"/>
  </read_chapter>
</xml_result>'''
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (path == '/api/xf/iat') {
          return http.Response(
            jsonEncode({'transcript': 'Retry succeeded.'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (path == '/api/grade-open') {
          return http.Response(
            jsonEncode({
              'score': 2.0,
              'hit': ['retry'],
              'missed': [],
              'feedback': '重试后评分成功',
              'provider': 'spark:spark-x2.6-4b',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final evaluator = CelstEvaluator(
        XfKeyPool(overrideEnvB64: ''),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv',
        backendTokenProvider: () => 'tok',
        httpClient: client,
        retryDelayProvider: (_, suggested) {
          recordedSuggested.add(suggested);
          return Duration.zero;
        },
      );

      final speechPcm = Uint8List(32000);
      final sbd = ByteData.sublistView(speechPcm);
      for (var i = 0; i < 8000; i++) {
        final s = (sin(2 * pi * 440 * i / 16000) * 5000).round();
        sbd.setInt16(i * 2, s, Endian.little);
      }
      final audio = RecordedAudio(
        pcmBytes: speechPcm,
        wavBytes: wrapPcm16kMonoAsWav(speechPcm),
        durationMs: 1000,
      );

      final pa = await evaluator.evaluatePartA(partA: buildTestPaper().partA, audio: audio);
      expect(pa.hasError, isFalse);
      expect(pa.score20, greaterThan(15));

      final pb = await evaluator.evaluateOpenQuestion(
        label: '五答 第 1 题',
        taskType: '角色扮演-盲听回答',
        prompt: 'Status?',
        keyPoints: const ['retry'],
        fullScore: 2.0,
        referenceAnswer: 'Retry succeeded.',
        audio: audio,
      );
      expect(pb.hasError, isFalse);
      expect(pb.transcript, 'Retry succeeded.');
      expect(pb.score, 2.0);
      expect(attempts['/api/xf/ise'], 2);
      expect(attempts['/api/xf/iat'], 2);
      expect(attempts['/api/grade-open'], 2);
      expect(recordedSuggested, [
        const Duration(seconds: 3),
        const Duration(seconds: 3),
        const Duration(seconds: 3),
      ]);

      // Exhausted 429s fail cleanly after 4 attempts
      attempts.clear();
      always429 = true;
      final exhausted = await evaluator.evaluatePartA(partA: buildTestPaper().partA, audio: audio);
      expect(exhausted.hasError, isTrue);
      expect(exhausted.statusNote, contains('429'));
      expect(attempts['/api/xf/ise'], 4);
    });

    test('CelstEvaluator splits 120s Part C PCM into <=45s chunks, stitches order, and retries only failed segment', () async {
      // Build 120s PCM (16kHz/16-bit mono) with quiet valleys at ~40s and ~80s.
      const totalSec = 120;
      const bytesPerSec = 32000;
      final longPcm = Uint8List(totalSec * bytesPerSec);
      final bd = ByteData.sublistView(longPcm);
      for (var s = 0; s < totalSec * 16000; s++) {
        final sec = s ~/ 16000;
        final inValley = (sec >= 39 && sec <= 40) || (sec >= 79 && sec <= 80);
        final amp = inValley ? 0 : 4000;
        final sample = amp == 0 ? 0 : (sin(2 * pi * 440 * s / 16000) * amp).round();
        bd.setInt16(s * 2, sample, Endian.little);
      }
      final audio = RecordedAudio(
        pcmBytes: longPcm,
        wavBytes: wrapPcm16kMonoAsWav(longPcm),
        durationMs: totalSec * 1000,
      );

      final uploadedChunkSizes = <int>[];
      var iatCallIndex = 0;
      var seg2FailedOnce = false;
      String? gradedTranscript;

      final client = MockClient((req) async {
        if (req.url.path == '/api/xf/iat') {
          iatCallIndex += 1;
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          final chunkBytes = base64Decode(body['pcm_b64'] as String);
          uploadedChunkSizes.add(chunkBytes.length);
          // Fail ONLY segment #2 once with HTTP 503; segments #1 and #3 must NOT be re-sent.
          if (iatCallIndex == 2 && !seg2FailedOnce) {
            seg2FailedOnce = true;
            return http.Response('transient upstream error', 503);
          }
          final segLabel = switch (uploadedChunkSizes.length) {
            1 => 'Tom was a taxi driver.',
            2 || 3 => 'He wrote songs in his spare time.',
            _ => 'Mary sang his song and won.',
          };
          return http.Response(
            jsonEncode({'transcript': segLabel}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/grade-open') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          gradedTranscript = body['student_transcript'] as String?;
          return http.Response(
            jsonEncode({
              'score': 21.5,
              'hit': ['taxi driver', 'won'],
              'missed': [],
              'feedback': '复述完整流畅',
              'provider': 'spark:spark-x2.6-4b',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final evaluator = CelstEvaluator(
        XfKeyPool(overrideEnvB64: ''),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv',
        backendTokenProvider: () => 'tok',
        httpClient: client,
        retryDelayProvider: (_, __) => Duration.zero,
      );

      final res = await evaluator.evaluateOpenQuestion(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'Tom 喜欢写歌并最终成名。',
        keyPoints: const ['taxi driver', 'won'],
        fullScore: 24.0,
        referenceAnswer: 'Tom wrote songs and Mary won.',
        audio: audio,
      );

      expect(res.hasError, isFalse);
      expect(res.score, 21.5);
      expect(seg2FailedOnce, isTrue);
      // 3 chunks + 1 retry of chunk #2 only = 4 total /api/xf/iat calls.
      expect(uploadedChunkSizes.length, 4);
      expect(uploadedChunkSizes[1], uploadedChunkSizes[2]);
      expect(uploadedChunkSizes.every((len) => len > 0 && len <= 45 * bytesPerSec), isTrue);
      expect(
        res.transcript,
        'Tom was a taxi driver. He wrote songs in his spare time. Mary sang his song and won.',
      );
      expect(gradedTranscript, res.transcript);
    });

    test('CelstEvaluator boosted retry for empty 120s Part C transcript sends only loudest segment', () async {
      const totalSec = 120;
      const bytesPerSec = 32000;
      final longPcm = Uint8List(totalSec * bytesPerSec);
      final bd = ByteData.sublistView(longPcm);
      for (var s = 0; s < totalSec * 16000; s++) {
        final sec = s ~/ 16000;
        // Segment 2 (around 50s..70s) is much louder than segments 1 and 3.
        final amp = (sec >= 50 && sec <= 70) ? 2000 : 500;
        final sample = (sin(2 * pi * 440 * s / 16000) * amp).round();
        bd.setInt16(s * 2, sample, Endian.little);
      }
      final audio = RecordedAudio(
        pcmBytes: longPcm,
        wavBytes: wrapPcm16kMonoAsWav(longPcm),
        durationMs: totalSec * 1000,
      );

      final uploadedSizes = <int>[];
      var callNum = 0;
      final client = MockClient((req) async {
        if (req.url.path == '/api/xf/iat') {
          callNum += 1;
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          final chunkBytes = base64Decode(body['pcm_b64'] as String);
          uploadedSizes.add(chunkBytes.length);
          if (callNum <= 3) {
            return http.Response(
              jsonEncode({'transcript': ''}),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(
            jsonEncode({'transcript': 'Recovered loudest segment.'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/grade-open') {
          return http.Response(
            jsonEncode({
              'score': 10.0,
              'hit': [],
              'missed': ['k1'],
              'feedback': 'ok',
              'provider': 'spark:spark-x2.6-4b',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final evaluator = CelstEvaluator(
        XfKeyPool(overrideEnvB64: ''),
        backendBaseUrlProvider: () => 'https://api.opencelst.cv',
        backendTokenProvider: () => 'tok',
        httpClient: client,
      );

      final res = await evaluator.evaluateOpenQuestion(
        label: 'Part C 故事复述',
        taskType: '故事复述',
        prompt: 'prompt',
        keyPoints: const ['k1'],
        fullScore: 24.0,
        referenceAnswer: 'ref',
        audio: audio,
      );

      expect(res.hasError, isFalse);
      expect(res.transcript, 'Recovered loudest segment.');
      expect(uploadedSizes.length, 4);
      expect(uploadedSizes.every((len) => len > 0 && len <= 45 * bytesPerSec), isTrue);
    });

    test('XfKeyPool normalizes swapped keys, demotes malformed 32-char pairs, isolates slots, and fails over on 401', () async {
      const hexKey = '0123456789abcdef0123456789abcdef';
      const b64Secret = 'YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4';
      const dup32 = 'ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ';

      final norm = normalizeXfKeyPair(' "$b64Secret" ', " '$hexKey' ");
      expect(norm.wasSwapped, isTrue);
      expect(norm.apiKey, hexKey);
      expect(norm.apiSecret, b64Secret);

      final pool = XfKeyPool(
        overrideEnvB64: '',
        randomizeStart: false,
        extraKeys: const [
          XfCredential(name: 'bad', appId: 'sameapp', apiKey: dup32, apiSecret: dup32),
          XfCredential(name: 'good', appId: 'sameapp', apiKey: b64Secret, apiSecret: hexKey),
        ],
      );
      expect(pool.keyCount, 2);
      expect(pool.allKeys.first.name, 'good');
      expect(pool.allKeys.first.apiKey, hexKey);
      expect(pool.allKeys.first.apiSecret, b64Secret);
      expect(pool.allKeys[0].slotKey, isNot(pool.allKeys[1].slotKey));

      final attempts = <String>[];
      final res = await pool.runWithFailover((cred) async {
        attempts.add(cred.name);
        if (cred.name == 'good') {
          throw XfApiException(401, 'unauthorized', cred.name);
        }
        return 'ok-${cred.name}';
      });
      expect(res, 'ok-bad');
      expect(attempts, ['good', 'bad']);
      expect(pool.isCoolingDown(pool.allKeys[0]), isTrue);
      expect(pool.isCoolingDown(pool.allKeys[1]), isFalse);
    });

    test('XfIseClient and XfIatClient auto-retry swapped pair and clock skew on HTTP 401 and redact secrets', () async {
      final prevOverrides = HttpOverrides.current;
      HttpOverrides.global = null;
      const realKey = '0123456789abcdef0123456789abcdef';
      const realSecret = 'YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4';
      const shiftedHours = 2;

      bool requireCalibratedClock = false;
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      final serverSub = server.listen((req) async {
        final authB64 = req.uri.queryParameters['authorization'] ?? '';
        final authDecoded = utf8.decode(base64.decode(authB64));
        final dateStr = req.uri.queryParameters['date'] ?? '';
        final reqDate = parseHttpDate(dateStr).toUtc();
        final nowUtc = DateTime.now().toUtc();
        final clockDiff = reqDate.difference(nowUtc).abs();
        final keyOk = authDecoded.contains('api_key="$realKey"');
        final clockOk = !requireCalibratedClock ||
            (clockDiff - const Duration(hours: shiftedHours)).abs() < const Duration(minutes: 2);

        if (!keyOk || !clockOk) {
          req.response.statusCode = 401;
          req.response.write('invalid signature $realSecret');
          await req.response.close();
          return;
        }
        final ws = await WebSocketTransformer.upgrade(req);
        if (req.uri.path == '/v2/open-ise') {
          ws.listen((msg) {
            final obj = jsonDecode(msg.toString()) as Map<String, dynamic>;
            final data = obj['data'] as Map<String, dynamic>?;
            if (data != null && data['status'] == 2) {
              const xml = '''
<xml_result>
  <read_chapter accuracy_score="95" fluency_score="92" integrity_score="100"
                total_score="95" is_rejected="false" except_info="0">
    <word content="test" total_score="95" dp_message="0" beg_pos="1" end_pos="20"/>
  </read_chapter>
</xml_result>''';
              ws.add(jsonEncode({
                'code': 0,
                'data': {'status': 2, 'data': base64.encode(utf8.encode(xml))},
              }));
            }
          });
        } else {
          ws.listen((msg) {
            final obj = jsonDecode(msg.toString()) as Map<String, dynamic>;
            final data = obj['data'] as Map<String, dynamic>?;
            if (data != null && data['status'] == 2) {
              ws.add(jsonEncode({
                'code': 0,
                'data': {
                  'status': 2,
                  'result': {
                    'ws': [
                      {
                        'cw': [
                          {'w': 'Recovered OK.'}
                        ]
                      }
                    ],
                  },
                },
              }));
            }
          });
        }
      });

      try {
        WebSocketChannel loopbackFactory(Uri uri) => WebSocketChannel.connect(
              uri.replace(scheme: 'ws', host: '127.0.0.1', port: server.port),
            );
        final ise = XfIseClient(channelFactory: loopbackFactory);
        final iat = XfIatClient(channelFactory: loopbackFactory);
        final pcm = Uint8List(6400);

        // 1) Swapped key/secret recovers automatically without throwing
        const swappedCred = XfCredential(
          name: 'swapped',
          appId: '12345678',
          apiKey: realSecret,
          apiSecret: realKey,
        );
        final iseSwapped = await ise.evaluateReadAloud(
          cred: swappedCred,
          category: 'read_chapter',
          text: 'test',
          pcmBytes: pcm,
        );
        expect(iseSwapped.hasError, isFalse);
        expect(iseSwapped.score20, greaterThan(15));

        final iatSwapped = await iat.transcribeLongEnglish(
          cred: swappedCred,
          pcmBytes: pcm,
        );
        expect(iatSwapped, 'Recovered OK.');

        // 2) Clock skew recovers via onClockCalibrationNeeded
        requireCalibratedClock = true;
        const validCred = XfCredential(
          name: 'skewed',
          appId: '12345678',
          apiKey: realKey,
          apiSecret: realSecret,
        );
        final iseSkewed = await ise.evaluateReadAloud(
          cred: validCred,
          category: 'read_chapter',
          text: 'test',
          pcmBytes: pcm,
          onClockCalibrationNeeded: () async => const Duration(hours: shiftedHours),
        );
        expect(iseSkewed.score20, greaterThan(15));

        final iatSkewed = await iat.transcribeLongEnglish(
          cred: validCred,
          pcmBytes: pcm,
          onClockCalibrationNeeded: () async => const Duration(hours: shiftedHours),
        );
        expect(iatSkewed, 'Recovered OK.');

        // 3) Exhausted auth failure throws XfApiException(401) with secret redacted
        const badCred = XfCredential(
          name: 'bad',
          appId: '99999999',
          apiKey: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
          apiSecret: realSecret,
        );
        await expectLater(
          () => ise.evaluateReadAloud(
            cred: badCred,
            category: 'read_chapter',
            text: 'test',
            pcmBytes: pcm,
          ),
          throwsA(
            isA<XfApiException>()
                .having((e) => e.code, 'code', 401)
                .having((e) => e.message.contains(realSecret), 'leaksSecret', isFalse),
          ),
        );
      } finally {
        await serverSub.cancel();
        await server.close(force: true);
        HttpOverrides.global = prevOverrides;
      }
    });

    test('CelstEvaluator retries read_sentence on 28676 and preserves rejection when both reject', () async {
      final prevOverrides = HttpOverrides.current;
      HttpOverrides.global = null;
      final seenCategories = <String>[];
      bool rejectSentenceToo = false;

      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      final serverSub = server.listen((req) async {
        final ws = await WebSocketTransformer.upgrade(req);
        String activeCategory = '';
        ws.listen((msg) {
          final obj = jsonDecode(msg.toString()) as Map<String, dynamic>;
          final business = obj['business'] as Map<String, dynamic>?;
          if (business != null && business['cmd'] == 'ssb') {
            activeCategory = business['category']?.toString() ?? '';
            seenCategories.add(activeCategory);
          }
          final data = obj['data'] as Map<String, dynamic>?;
          if (data != null && data['status'] == 2) {
            final shouldReject =
                activeCategory == 'read_chapter' || rejectSentenceToo;
            final xml = shouldReject
                ? '''
<xml_result>
  <read_chapter accuracy_score="100" fluency_score="100" integrity_score="100"
                total_score="100" is_rejected="true" except_info="28676" reject_type="128"/>
</xml_result>'''
                : '''
<xml_result>
  <read_sentence>
    <rec_paper>
      <read_chapter accuracy_score="96" fluency_score="94" integrity_score="100"
                    total_score="96" is_rejected="false" except_info="0" reject_type="0">
        <word content="good" total_score="96" dp_message="0" beg_pos="10" end_pos="30"/>
      </read_chapter>
    </rec_paper>
  </read_sentence>
</xml_result>''';
            ws.add(jsonEncode({
              'code': 0,
              'data': {'status': 2, 'data': base64.encode(utf8.encode(xml))},
            }));
          }
        });
      });

      try {
        final pool = XfKeyPool(
          overrideEnvB64: '',
          randomizeStart: false,
          extraKeys: const [
            XfCredential(
              name: 'direct1',
              appId: '12345678',
              apiKey: '0123456789abcdef0123456789abcdef',
              apiSecret: 'YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4',
            ),
          ],
        );
        final evaluator = CelstEvaluator(
          pool,
          iseClient: XfIseClient(
            channelFactory: (uri) => WebSocketChannel.connect(
              uri.replace(scheme: 'ws', host: '127.0.0.1', port: server.port),
            ),
          ),
        );

        final speechPcm = Uint8List(32000);
        final sbd = ByteData.sublistView(speechPcm);
        for (var i = 0; i < 8000; i++) {
          final s = (sin(2 * pi * 440 * i / 16000) * 5000).round();
          sbd.setInt16(i * 2, s, Endian.little);
        }
        final audio = RecordedAudio(
          pcmBytes: speechPcm,
          wavBytes: wrapPcm16kMonoAsWav(speechPcm),
          durationMs: 1000,
        );

        // 1) read_chapter 28676 -> read_sentence succeeds
        final recovered = await evaluator.evaluatePartA(
          partA: buildTestPaper().partA,
          audio: audio,
        );
        expect(seenCategories, ['read_chapter', 'read_sentence']);
        expect(recovered.isRejected, isFalse);
        expect(recovered.exceptInfo, 0);
        expect(recovered.score20, greaterThan(15));
        expect(recovered.words.length, 1);

        // 2) Both reject -> stays rejected with 0 score
        seenCategories.clear();
        rejectSentenceToo = true;
        final rejected = await evaluator.evaluatePartA(
          partA: buildTestPaper().partA,
          audio: audio,
        );
        expect(seenCategories, ['read_chapter', 'read_sentence']);
        expect(rejected.isRejected, isTrue);
        expect(rejected.exceptInfo, 28676);
        expect(rejected.score20, 0.0);
        expect(rejected.words, isEmpty);
      } finally {
        await serverSub.cancel();
        await server.close(force: true);
        HttpOverrides.global = prevOverrides;
      }
    });

    test('AiPaperService polls /api/generate-paper/jobs end-to-end and downloads valid zip', () async {
      final fixturePaper = buildTestPaper();
      final archive = Archive();
      final manifestBytes = utf8.encode(jsonEncode(fixturePaper.toJson()));
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final fakeMp3 = Uint8List.fromList(List.filled(2048, 7));
      for (final p in [
        fixturePaper.partA.modelAudio,
        fixturePaper.partB.dialogueAudio,
        fixturePaper.partC.storyAudio,
        ...fixturePaper.partB.threeQuestions.map((q) => q.computerReplyAudio),
        ...fixturePaper.partB.fiveAnswers.map((q) => q.questionAudio),
      ]) {
        archive.addFile(ArchiveFile(p, fakeMp3.length, fakeMp3));
      }
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      var pollCount = 0;
      final seen = <String>[];
      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-e2e-1',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '正在初始化...',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'pending', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-e2e-1') {
          pollCount += 1;
          if (pollCount == 1) {
            return http.Response(
              jsonEncode({
                'job_id': 'job-e2e-1',
                'status': 'running',
                'progress': 52,
                'current_step': 'llm_script',
                'message': '引擎：spark:spark-x2.6-4b',
                'elapsed_sec': 4,
                'steps': [
                  {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': '5 个片段'},
                  {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'running', 'detail': ''},
                ],
              }),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(
            jsonEncode({
              'job_id': 'job-e2e-1',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '模拟卷已生成并校验完成',
              'elapsed_sec': 9,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': '5 个片段'},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'done', 'detail': '完成'},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-e2e-1/download') {
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {'content-type': 'application/zip'},
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      final events = <AiGenerationProgress>[];
      final paper = await svc.generatePaper(
        difficulty: ExamDifficulty.standard,
        onProgress: events.add,
      );

      expect(paper.id, fixturePaper.id);
      expect(events, isNotEmpty);
      double prev = -1;
      for (final e in events) {
        expect(e.progress, greaterThanOrEqualTo(prev));
        expect(e.isEstimated, isFalse);
        prev = e.progress;
      }
      expect(events.last.progress, 1.0);
      expect(seen.first, 'POST /api/generate-paper/jobs');
      expect(seen.last, 'GET /api/generate-paper/jobs/job-e2e-1/download');
    });

    test('AiPaperService omits Content-Type on GET and recovers from transient poll/download errors', () async {
      final fixturePaper = buildTestPaper();
      final archive = Archive();
      final manifestBytes = utf8.encode(jsonEncode(fixturePaper.toJson()));
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final fakeMp3 = Uint8List.fromList(List.filled(2048, 5));
      for (final p in [
        fixturePaper.partA.modelAudio,
        fixturePaper.partB.dialogueAudio,
        fixturePaper.partC.storyAudio,
        ...fixturePaper.partB.threeQuestions.map((q) => q.computerReplyAudio),
        ...fixturePaper.partB.fiveAnswers.map((q) => q.questionAudio),
      ]) {
        archive.addFile(ArchiveFile(p, fakeMp3.length, fakeMp3));
      }
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      var pollAttempt = 0;
      var dlAttempt = 0;
      final getHadContentType = <String>[];
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-retry-1',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-retry-1') {
          if (req.headers.keys.any((k) => k.toLowerCase() == 'content-type')) {
            getHadContentType.add(req.url.path);
          }
          pollAttempt += 1;
          if (pollAttempt == 1) {
            throw http.ClientException('Failed to fetch', req.url);
          }
          if (pollAttempt == 2) {
            return http.Response('error code: 502', 502);
          }
          if (pollAttempt == 3) {
            return http.Response('Service Unavailable', 503);
          }
          return http.Response(
            jsonEncode({
              'job_id': 'job-retry-1',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '完成',
              'elapsed_sec': 8,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-retry-1/download') {
          if (req.headers.keys.any((k) => k.toLowerCase() == 'content-type')) {
            getHadContentType.add(req.url.path);
          }
          dlAttempt += 1;
          if (dlAttempt == 1) {
            throw http.ClientException('Failed to fetch', req.url);
          }
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {'content-type': 'application/zip'},
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      final events = <AiGenerationProgress>[];
      final paper = await svc.generatePaper(
        difficulty: ExamDifficulty.standard,
        onProgress: events.add,
      );

      expect(paper.id, fixturePaper.id);
      expect(getHadContentType, isEmpty);
      expect(pollAttempt, 4);
      expect(dlAttempt, 2);
      expect(events.any((e) => e.detail.contains('网络波动')), isTrue);
      expect(events.last.progress, 1.0);
    });

    test('AiPaperService fails after exceeding max consecutive transient poll errors', () async {
      var pollCalls = 0;
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-retry-fail',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-retry-fail') {
          pollCalls += 1;
          throw http.ClientException('Failed to fetch', req.url);
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      await expectLater(
        () => svc.generatePaper(difficulty: ExamDifficulty.standard),
        throwsA(isA<StateError>()),
      );
      expect(pollCalls, 7);
    });

    test('AiPaperService falls back to zero-preflight /papers/<id>.zip when primary /download fails', () async {
      final fixturePaper = buildTestPaper();
      final archive = Archive();
      final manifestBytes = utf8.encode(jsonEncode(fixturePaper.toJson()));
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final fakeMp3 = Uint8List.fromList(List.filled(2048, 7));
      for (final p in [
        fixturePaper.partA.modelAudio,
        fixturePaper.partB.dialogueAudio,
        fixturePaper.partC.storyAudio,
        ...fixturePaper.partB.threeQuestions.map((q) => q.computerReplyAudio),
        ...fixturePaper.partB.fiveAnswers.map((q) => q.questionAudio),
      ]) {
        archive.addFile(ArchiveFile(p, fakeMp3.length, fakeMp3));
      }
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      var primaryDlCalls = 0;
      var fallbackDlCalls = 0;
      final fallbackHeaders = <String, String>{};
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-fb-1',
              'paper_id': 'celst-fb-paper',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-fb-1') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-fb-1',
              'paper_id': 'celst-fb-paper',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '模拟卷已生成并校验完成',
              'elapsed_sec': 12,
              'download_url': '/papers/celst-fb-paper.zip',
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
                {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'done', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-fb-1/download') {
          primaryDlCalls += 1;
          throw http.ClientException('Failed to fetch', req.url);
        }
        if (req.method == 'GET' && req.url.path == '/papers/celst-fb-paper.zip') {
          fallbackDlCalls += 1;
          fallbackHeaders.addAll(req.headers);
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {'content-type': 'application/zip'},
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(
        apiBaseUrl: 'https://api.opencelst.cv',
        apiToken: 'secret-tok',
      ));

      final events = <AiGenerationProgress>[];
      final paper = await svc.generatePaper(
        difficulty: ExamDifficulty.standard,
        onProgress: events.add,
      );

      expect(paper.id, fixturePaper.id);
      expect(primaryDlCalls, 2);
      expect(fallbackDlCalls, 1);
      expect(fallbackHeaders.keys.any((k) => k.toLowerCase() == 'x-access-token'), isFalse);
      expect(fallbackHeaders.keys.any((k) => k.toLowerCase() == 'content-type'), isFalse);
      double prev = -1;
      for (final e in events) {
        expect(e.progress, greaterThanOrEqualTo(prev));
        prev = e.progress;
      }
      expect(events.first.progress, lessThan(1.0));
      expect(events.any((e) => e.detail.contains('备用通道')), isTrue);
      expect(events.last.progress, 1.0);
    });

    test('AiPaperService preserves high progress and fails last step when all downloads fail', () async {
      var primaryDlCalls = 0;
      var fallbackDlCalls = 0;
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-fb-fail',
              'paper_id': 'celst-fb-fail',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'pending', 'detail': ''},
                {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'pending', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-fb-fail') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-fb-fail',
              'paper_id': 'celst-fb-fail',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '模拟卷已生成并校验完成',
              'elapsed_sec': 15,
              'download_url': '/papers/celst-fb-fail.zip',
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'done', 'detail': ''},
                {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'done', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-fb-fail/download') {
          primaryDlCalls += 1;
          throw http.ClientException('Failed to fetch', req.url);
        }
        if (req.method == 'GET' && req.url.path == '/papers/celst-fb-fail.zip') {
          fallbackDlCalls += 1;
          throw http.ClientException('Failed to fetch', req.url);
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      final events = <AiGenerationProgress>[];
      await expectLater(
        () => svc.generatePaper(
          difficulty: ExamDifficulty.standard,
          onProgress: events.add,
        ),
        throwsA(isA<StateError>()),
      );

      expect(primaryDlCalls, 2);
      expect(fallbackDlCalls, 3);
      expect(events, isNotEmpty);
      final last = events.last;
      expect(last.failed, isTrue);
      expect(last.progress, greaterThanOrEqualTo(0.90));
      expect(last.progress, lessThan(1.0));
      expect(last.steps.firstWhere((s) => s.key == 'llm_script').status, AiStepStatus.done);
      expect(last.steps.firstWhere((s) => s.key == 'zip_verify').status, AiStepStatus.failed);
    });

    test('AiPaperService.generatePaper aborts polling immediately when cancelToken is cancelled and notifies backend', () async {
      final seen = <String>[];
      var sparkCalls = 0;
      final cancelToken = AiGenerationCancelToken();
      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-cancel-unit',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'running', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-cancel-unit') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-cancel-unit',
              'status': 'running',
              'progress': 32,
              'current_step': 'llm_script',
              'message': '命制中',
              'elapsed_sec': 2,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'running', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/job-cancel-unit/cancel') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-cancel-unit',
              'status': 'cancelled',
              'progress': 32,
              'current_step': 'llm_script',
              'message': '用户已取消出卷',
              'elapsed_sec': 2,
              'steps': [],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });
      final sparkUnused = MockClient((req) async {
        sparkCalls += 1;
        return http.Response('{}', 500);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: const Duration(seconds: 5),
        sparkGraderFactory: (cfg) => XfSparkGrader(
          apiKey: cfg.sparkApiKey,
          httpClient: sparkUnused,
        ),
      );
      await svc.saveConfig(const AiPaperConfig(
        apiBaseUrl: 'https://api.opencelst.cv',
        sparkApiKey: 'unused-spark-key',
      ));

      await expectLater(
        () => svc.generatePaper(
          difficulty: ExamDifficulty.standard,
          cancelToken: cancelToken,
          onProgress: (prog) {
            if (prog.progress >= 0.30) {
              cancelToken.cancel();
            }
          },
        ),
        throwsA(isA<AiGenerationCancelledException>()),
      );
      await Future<void>.delayed(Duration.zero);

      expect(sparkCalls, 0);
      expect(seen, contains('POST /api/generate-paper/jobs'));
      expect(seen, contains('GET /api/generate-paper/jobs/job-cancel-unit'));
      expect(seen, contains('POST /api/generate-paper/jobs/job-cancel-unit/cancel'));
      expect(
        seen.where((s) => s == 'GET /api/generate-paper/jobs/job-cancel-unit').length,
        1,
      );
    });

    test('AiPaperService.generatePaper cancels in-flight job creation by paper_id and by job_id when response arrives', () async {
      final seen = <String>[];
      String? createdPaperId;
      String? cancelledPaperId;
      var sparkCalls = 0;
      final createGate = Completer<http.Response>();
      final cancelToken = AiGenerationCancelToken();

      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          createdPaperId = body['paper_id']?.toString();
          return createGate.future;
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/cancel') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          cancelledPaperId = body['paper_id']?.toString();
          return http.Response(
            jsonEncode({'status': 'cancelled', 'paper_id': cancelledPaperId}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/job-race-1/cancel') {
          return http.Response(
            jsonEncode({'job_id': 'job-race-1', 'status': 'cancelled'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('unexpected', 500);
      });

      final sparkUnused = MockClient((req) async {
        sparkCalls += 1;
        return http.Response('{}', 500);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
        sparkGraderFactory: (cfg) => XfSparkGrader(
          apiKey: cfg.sparkApiKey,
          httpClient: sparkUnused,
        ),
      );
      await svc.saveConfig(const AiPaperConfig(
        apiBaseUrl: 'https://api.opencelst.cv',
        sparkApiKey: 'test-key-must-not-run',
      ));

      final future = svc.generatePaper(
        difficulty: ExamDifficulty.standard,
        cancelToken: cancelToken,
      );
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(seen, contains('POST /api/generate-paper/jobs'));
      expect(createdPaperId, isNotNull);

      cancelToken.cancel();
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(seen, contains('POST /api/generate-paper/jobs/cancel'));
      expect(cancelledPaperId, createdPaperId);

      createGate.complete(
        http.Response(
          jsonEncode({
            'job_id': 'job-race-1',
            'paper_id': createdPaperId,
            'status': 'queued',
            'progress': 0,
            'current_step': 'video_clips',
            'message': '排队中',
            'elapsed_sec': 0,
            'steps': [],
          }),
          202,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        ),
      );

      await expectLater(
        () => future,
        throwsA(isA<AiGenerationCancelledException>()),
      );
      await Future<void>.delayed(Duration.zero);

      expect(sparkCalls, 0);
      expect(seen, contains('POST /api/generate-paper/jobs/job-race-1/cancel'));
      expect(seen.any((s) => s.startsWith('GET ')), isFalse);
    });

    test('AiPaperService.generatePaper retries backend cancel notification on transient 503', () async {
      var cancelAttempts = 0;
      final cancelToken = AiGenerationCancelToken();

      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-retry-cancel',
              'status': 'queued',
              'progress': 5,
              'current_step': 'video_clips',
              'message': '排队中',
              'elapsed_sec': 0,
              'steps': [],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-retry-cancel') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-retry-cancel',
              'status': 'running',
              'progress': 35,
              'current_step': 'llm_script',
              'message': '命制中',
              'elapsed_sec': 1,
              'steps': [],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/job-retry-cancel/cancel') {
          cancelAttempts += 1;
          if (cancelAttempts == 1) {
            return http.Response('temporarily unavailable', 503);
          }
          return http.Response(
            jsonEncode({'job_id': 'job-retry-cancel', 'status': 'cancelled'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('unexpected', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      await expectLater(
        () => svc.generatePaper(
          difficulty: ExamDifficulty.standard,
          cancelToken: cancelToken,
          onProgress: (prog) {
            if (prog.progress >= 0.30) {
              cancelToken.cancel();
            }
          },
        ),
        throwsA(isA<AiGenerationCancelledException>()),
      );
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(cancelAttempts, 2);
    });

    test('AiPaperService falls back to legacy POST /api/generate-paper with estimated progress on 404', () async {
      final fixturePaper = buildTestPaper();
      final archive = Archive();
      final manifestBytes = utf8.encode(jsonEncode(fixturePaper.toJson()));
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final fakeMp3 = Uint8List.fromList(List.filled(2048, 3));
      for (final p in [
        fixturePaper.partA.modelAudio,
        fixturePaper.partB.dialogueAudio,
        fixturePaper.partC.storyAudio,
        ...fixturePaper.partB.threeQuestions.map((q) => q.computerReplyAudio),
        ...fixturePaper.partB.fiveAnswers.map((q) => q.questionAudio),
      ]) {
        archive.addFile(ArchiveFile(p, fakeMp3.length, fakeMp3));
      }
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final client = MockClient((req) async {
        if (req.url.path == '/api/generate-paper/jobs') {
          return http.Response('Not Found', 404);
        }
        if (req.url.path == '/api/generate-paper') {
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {'content-type': 'application/zip'},
          );
        }
        return http.Response('unexpected', 404);
      });

      final svc = AiPaperService(XfKeyPool(), httpClient: client);
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      final events = <AiGenerationProgress>[];
      final paper = await svc.generatePaper(
        difficulty: ExamDifficulty.basic,
        onProgress: events.add,
      );
      expect(paper.id, fixturePaper.id);
      expect(events.any((e) => e.isEstimated), isTrue);
      expect(events.last.progress, 1.0);
    });

    test('ThemeController persists ThemeMode', () async {
      SharedPreferences.setMockInitialValues({});
      final ctrl = ThemeController();
      expect(ctrl.mode, ThemeMode.system);
      await ctrl.load();

      await ctrl.setMode(ThemeMode.dark);
      expect(ctrl.mode, ThemeMode.dark);

      final reloaded = ThemeController();
      await reloaded.load();
      expect(reloaded.mode, ThemeMode.dark);

      await reloaded.setMode(ThemeMode.light);
      final reloadedLight = ThemeController();
      await reloadedLight.load();
      expect(reloadedLight.mode, ThemeMode.light);
      ctrl.dispose();
      reloaded.dispose();
      reloadedLight.dispose();
    });

    test('GlyphGuard ensure handles Core and rare CJK characters safely', () async {
      GlyphGuard.resetForTesting();
      await GlyphGuard.ensure('广东省普通高考英语听说模拟 ŋɒɔəɜɪʃʊʌʒː ②③');
      await GlyphGuard.ensurePaper(buildTestPaper());
      // Rare CJK character outside GB2312 should not throw
      await GlyphGuard.ensure('生僻字测试：𠮷𠀀龘靐');
    });

    test('PaperRepository imports unified .zip with media/ layout, flow, prompts, and SRT', () {
      const srt = '''
1
00:00:00,000 --> 00:00:03,000
Welcome to CELST.
''';
      final manifest = <String, dynamic>{
        'id': 'standard-demo',
        'title': 'Standard Demo',
        'flow': {
          'partAPrepSec': 60,
          'partBReplyPlayCount': 2,
          'partBReplyGapMs': 2000,
          'partBAnsLeadPauseMs': 900,
          'partBAnsPlayCount': 2,
          'partBAnsGapMs': 2000,
          'partCInterPlayGapSec': 5,
        },
        'prompts': {
          'partA_prep': 'media/prompts/partA_prep.mp3',
        },
        'partA': {
          'text': 'Reading every morning helps students build a steady habit.',
          'videoAsset': 'media/partA/video.mp4',
        },
        'partB': {
          'scenarioZh': '情景介绍',
          'vocabLabel': '参考词汇',
          'dialogueAudio': 'media/partB/dialogue.mp3',
          'dialoguePlayCount': 1,
          'threeQuestions': List.generate(
            3,
            (i) => {
              'promptZh': '第${i + 1}问',
              'computerReplyAudio': 'media/partB/reply${i + 1}.mp3',
              'computerReplyTranscript': 'Reply ${i + 1}.',
            },
          ),
          'fiveAnswers': List.generate(
            5,
            (i) => {
              'questionAudio': 'media/partB/question${i + 1}.mp3',
              'questionEn': 'Question ${i + 1}?',
            },
          ),
        },
        'partC': {
          'storyHintZh': '梗概',
          'keywords': [
            {'en': 'habit', 'zh': '习惯'},
          ],
          'storyAudio': 'media/partC/story.mp3',
          'storyTranscript': 'Tom built a good habit every morning.',
          'keyPoints': ['built a good habit'],
        },
      };

      final archive = Archive();
      final mBytes = utf8.encode(jsonEncode(manifest));
      archive.addFile(ArchiveFile('manifest.json', mBytes.length, mBytes));
      final fakeAudio = Uint8List.fromList(List.filled(16, 2));
      for (final path in [
        'media/prompts/partA_prep.mp3',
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
      final fakeMp4 = Uint8List.fromList([0, 0, 0, 24, 102, 116, 121, 112]);
      archive.addFile(ArchiveFile('media/partA/video.mp4', fakeMp4.length, fakeMp4));
      final srtBytes = utf8.encode(srt);
      archive.addFile(ArchiveFile('media/partA/subtitles.srt', srtBytes.length, srtBytes));
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final imported = PaperRepository.importFromZipBytes(zipBytes, fileName: 'standard-demo.zip');
      expect(imported.partAVideoBytes, fakeMp4);
      expect(imported.partA.modelAudio, isEmpty);
      expect(imported.partA.subtitles.length, 1);
      expect(imported.prompts['partA_prep'], 'media/prompts/partA_prep.mp3');
      expect(imported.flow.partBReplyGapMs, 2000);
      expect(imported.effectiveReplyGapMs(imported.partB.threeQuestions.first), 2000);
      expect(
        imported.effectiveReplyGapMs(
          const RolePlayAskItem(
            promptZh: '问',
            computerReplyAudio: 'media/partB/reply1.mp3',
            computerReplyTranscript: 'Reply.',
            replyGapMs: 2700,
          ),
        ),
        2000,
      );

      final reExportedBytes = PaperRepository.exportToZipBytes(imported);
      final reImported = PaperRepository.importFromZipBytes(
        reExportedBytes,
        fileName: 'reexported.zip',
      );
      expect(reImported.id, imported.id);
      expect(reImported.title, imported.title);
      expect(reImported.partAVideoBytes, fakeMp4);
      expect(reImported.audioAssets.keys, contains('media/partC/story.mp3'));
      expect(
        imported.effectiveReplyGapMs(
          const RolePlayAskItem(
            promptZh: '问',
            computerReplyAudio: 'media/partB/reply1.mp3',
            computerReplyTranscript: 'Reply.',
            replyGapMs: 0,
          ),
        ),
        2000,
      );
      expect(
        imported.effectiveReplyGapMs(
          const RolePlayAskItem(
            promptZh: '问',
            computerReplyAudio: 'media/partB/reply1.mp3',
            computerReplyTranscript: 'Reply.',
            replyGapMs: 6500,
          ),
        ),
        6500,
      );
      expect(imported.partB.dialoguePlayCount, 1);
      expect(imported.flow.partBAnsPlayCount, 2);
      expect(imported.flow.partBAnsGapMs, 2000);
      expect(imported.effectiveReplyPlayCount(imported.partB.threeQuestions.first), 2);
      expect(imported.effectiveQuestionIncludesLeadIn(imported.partB.fiveAnswers.first), isFalse);
      expect(imported.effectiveQuestionPlayCount(imported.partB.fiveAnswers.first), 2);
      expect(imported.effectiveQuestionGapMs(imported.partB.fiveAnswers.first), 2000);
      expect(
        imported.effectiveQuestionGapMs(
          const RolePlayAnswerItem(
            questionAudio: 'media/partB/question1.mp3',
            questionEn: 'Why?',
            questionGapMs: 2700,
          ),
        ),
        2000,
      );
      expect(
        imported.effectiveQuestionGapMs(
          const RolePlayAnswerItem(
            questionAudio: 'media/partB/question1.mp3',
            questionEn: 'Why?',
            questionGapMs: 0,
          ),
        ),
        2000,
      );
      expect(
        imported.effectiveQuestionGapMs(
          const RolePlayAnswerItem(
            questionAudio: 'media/partB/question1.mp3',
            questionEn: 'Why?',
            questionGapMs: 6500,
          ),
        ),
        6500,
      );

      // Legacy online-bank ZIP with partBAnsPlayCount=1 and item questionPlayCount=1
      // must still play twice for local audio assets.
      final legacyManifest = Map<String, dynamic>.from(manifest)
        ..['flow'] = {
          'partAPrepSec': 60,
          'partBReplyPlayCount': 2,
          'partBReplyGapMs': 2000,
          'partBAnsLeadPauseMs': 900,
          'partBAnsPlayCount': 1,
          'partCInterPlayGapSec': 5,
        }
        ..['partB'] = {
          ...(manifest['partB'] as Map<String, dynamic>),
          'fiveAnswers': List.generate(
            5,
            (i) => {
              'questionAudio': 'media/partB/question${i + 1}.mp3',
              'questionEn': 'Question ${i + 1}?',
              'questionPlayCount': 1,
            },
          ),
        };
      final legacyPaper = CelstPaper.fromJson(
        legacyManifest,
        audioAssets: imported.audioAssets,
      );
      expect(legacyPaper.effectiveQuestionPlayCount(legacyPaper.partB.fiveAnswers.first), 2);
      expect(legacyPaper.effectiveQuestionGapMs(legacyPaper.partB.fiveAnswers.first), 2000);

      // Split real paper plays both reply and question 2x with 2s gap and uses built-in lead-in
      final realJson = jsonDecode(File('papers/real/2023-A.json').readAsStringSync()) as Map<String, dynamic>;
      final realPaper = CelstPaper.fromJson(realJson);
      final realReply = realPaper.partB.threeQuestions.first;
      final realQ = realPaper.partB.fiveAnswers.first;
      expect(realPaper.effectiveReplyPlayCount(realReply), 2);
      expect(realPaper.effectiveReplyGapMs(realReply), 2000);
      expect(realReply.replyEndSec! - realReply.replyStartSec!, inInclusiveRange(10.0, 42.0));
      expect(realPaper.effectiveQuestionIncludesLeadIn(realQ), isFalse);
      expect(realPaper.effectiveQuestionPlayCount(realQ), 2);
      expect(realPaper.effectiveQuestionGapMs(realQ), 2000);
      expect(realQ.questionEndSec! - realQ.questionStartSec!, inInclusiveRange(1.2, 7.5));

      // Regression: previously clipped Five Answers tails preserve trailing speech + pad
      final p2021C = CelstPaper.fromJson(
        jsonDecode(File('papers/real/2021-C.json').readAsStringSync()) as Map<String, dynamic>,
      );
      final q2021C = p2021C.partB.fiveAnswers.first;
      expect(q2021C.questionEndSec! - q2021C.questionStartSec!, greaterThanOrEqualTo(3.5));
      final p2024A = CelstPaper.fromJson(
        jsonDecode(File('papers/real/2024-A.json').readAsStringSync()) as Map<String, dynamic>,
      );
      final q2024A = p2024A.partB.fiveAnswers.first;
      expect(q2024A.questionEndSec! - q2024A.questionStartSec!, greaterThanOrEqualTo(1.8));

      // Legacy unsplit remote composite 5A segment still skips duplicate lead-in and plays 1x
      const legacyCompositeQ = RolePlayAnswerItem(
        questionAudio: 'audio/partB_q1.mp3',
        questionEn: 'How many times has Tom read the novel?',
        questionStartSec: 368.4,
        questionEndSec: 380.4,
      );
      expect(realPaper.effectiveQuestionIncludesLeadIn(legacyCompositeQ), isTrue);
      expect(realPaper.effectiveQuestionPlayCount(legacyCompositeQ), 1);

      // Validator rejects invalid replyGapMs / questionGapMs / includesLeadIn
      final invalidPartBManifest = Map<String, dynamic>.from(manifest)
        ..['partB'] = {
          ...(manifest['partB'] as Map<String, dynamic>),
          'threeQuestions': List.generate(
            3,
            (i) => {
              'promptZh': '问 ${i + 1}',
              'computerReplyAudio': 'media/partB/reply${i + 1}.mp3',
              'computerReplyTranscript': 'Reply ${i + 1}.',
              'replyPlayCount': 2,
              'replyGapMs': i == 0 ? -10 : 5000,
            },
          ),
        };
      final invalidPartBBytes = utf8.encode(jsonEncode(invalidPartBManifest));
      final invalidPartBArchive = Archive()
        ..addFile(ArchiveFile('manifest.json', invalidPartBBytes.length, invalidPartBBytes));
      for (final path in [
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
        'media/prompts/partA_prep.mp3',
        'media/partA/video.mp4',
      ]) {
        invalidPartBArchive.addFile(ArchiveFile(path, fakeAudio.length, fakeAudio));
      }
      expect(
        () => PaperRepository.importFromZipBytes(
          Uint8List.fromList(ZipEncoder().encode(invalidPartBArchive)),
          fileName: 'bad-gap.zip',
        ),
        throwsFormatException,
      );

      // Missing custom prompt file rejected
      final badArchive = Archive();
      badArchive.addFile(ArchiveFile('manifest.json', mBytes.length, mBytes));
      for (final path in [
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
        badArchive.addFile(ArchiveFile(path, fakeAudio.length, fakeAudio));
      }
      badArchive.addFile(ArchiveFile('media/partA/video.mp4', fakeMp4.length, fakeMp4));
      final badZip = Uint8List.fromList(ZipEncoder().encode(badArchive));
      expect(
        () => PaperRepository.importFromZipBytes(badZip, fileName: 'bad-v3.zip'),
        throwsA(isA<FormatException>()),
      );
    });

    test('AiPaperService uses 360s default timeout and cancels backend job on timeout', () async {
      expect(
        AiPaperService.defaultBackendJobTimeout,
        const Duration(seconds: 360),
      );
      SharedPreferences.setMockInitialValues({});
      final seen = <String>[];
      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-timeout-1',
              'status': 'running',
              'progress': 25,
              'current_step': 'llm_script',
              'message': '正在生成',
              'elapsed_sec': 1,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'running', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-timeout-1') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-timeout-1',
              'status': 'running',
              'progress': 25,
              'current_step': 'llm_script',
              'message': '正在生成',
              'elapsed_sec': 1,
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 视频素材', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制全卷剧本', 'status': 'running', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/job-timeout-1/cancel') {
          return http.Response(
            jsonEncode({'job_id': 'job-timeout-1', 'status': 'cancelled'}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: const Duration(milliseconds: 10),
        backendJobTimeout: const Duration(milliseconds: 50),
      );
      expect(svc.pollInterval, const Duration(milliseconds: 10));
      final defaultSvc = AiPaperService(XfKeyPool());
      expect(defaultSvc.backendJobTimeout, const Duration(seconds: 360));
      expect(defaultSvc.pollInterval, const Duration(milliseconds: 900));

      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));

      await expectLater(
        () => svc.generatePaper(difficulty: ExamDifficulty.challenge),
        throwsA(
          isA<StateError>().having(
            (e) => e.message,
            'message',
            allOf(
              contains('TimeoutException'),
              contains('云端出卷任务超时'),
            ),
          ),
        ),
      );
      await Future<void>.delayed(const Duration(milliseconds: 30));
      expect(
        seen,
        contains('POST /api/generate-paper/jobs/job-timeout-1/cancel'),
      );
    });

    test('AiPaperService sends stable client_id and cancels orphaned job on startup', () async {
      final seen = <String>[];
      String? firstClientId;
      String? secondClientId;
      var postCount = 0;

      SharedPreferences.setMockInitialValues({
        'opencelst_ai_active_job_v1': 'orphan-job-99',
      });

      final client = MockClient((req) async {
        seen.add('${req.method} ${req.url.path}');
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs/orphan-job-99/cancel') {
          return http.Response(jsonEncode({'job_id': 'orphan-job-99', 'status': 'cancelled'}), 200);
        }
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          postCount += 1;
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          if (postCount == 1) {
            firstClientId = body['client_id']?.toString();
          } else {
            secondClientId = body['client_id']?.toString();
          }
          return http.Response(
            jsonEncode({
              'job_id': 'job-cid-$postCount',
              'status': 'failed',
              'progress': 10,
              'current_step': 'video_clips',
              'error': 'stop',
              'elapsed_sec': 1,
              'steps': const [],
            }),
            202,
          );
        }
        if (req.method == 'GET' && req.url.path.startsWith('/api/generate-paper/jobs/job-cid-')) {
          return http.Response(
            jsonEncode({
              'job_id': req.url.pathSegments.last,
              'status': 'failed',
              'progress': 10,
              'current_step': 'video_clips',
              'error': 'stop',
              'elapsed_sec': 1,
              'steps': const [],
            }),
            200,
          );
        }
        return http.Response('not found', 404);
      });

      final svc = AiPaperService(XfKeyPool(), httpClient: client, pollInterval: Duration.zero);
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));
      // Item 21: background AI jobs must NOT be silently cancelled on reload/startup.
      await svc.cancelOrphanedJobIfAny();
      expect(seen, isNot(contains('POST /api/generate-paper/jobs/orphan-job-99/cancel')));
      final prefs = await SharedPreferences.getInstance();

      await expectLater(() => svc.generatePaper(), throwsA(isA<StateError>()));
      await expectLater(() => svc.generatePaper(), throwsA(isA<StateError>()));
      expect(firstClientId, isNotNull);
      expect(firstClientId, isNotEmpty);
      expect(firstClientId, secondClientId);
      expect(prefs.getString('opencelst_ai_active_job_v1'), isNull);
    });
  });

  group('Pro membership & quota rules', () {
    test('UserAccount parses permanent, timed Pro, and free quotas accurately', () {
      final permanent = UserAccount.fromJson({
        'user_id': '10000001',
        'username': 'ZZY',
        'is_pro': true,
        'pro_permanent': true,
        'pro_status': 'permanent',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 5,
          'ai_gen_limit': null,
          'ai_gen_remaining': null,
          'daily_exam_used': 9,
          'daily_exam_limit': null,
          'daily_exam_remaining': null,
          'daily_exam_day': '2026-12-27',
          'allowed_ai_paper_ids': <String>[],
        },
      });
      expect(permanent.isProActive, isTrue);
      expect(permanent.proPermanent, isTrue);
      expect(permanent.canGenerateAiPaper, isTrue);
      expect(permanent.hasDailyExamRemaining, isTrue);
      expect(permanent.canAccessPaperId('2018-E'), isTrue);

      final free = UserAccount.fromJson({
        'user_id': '10000003',
        'username': 'Student',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 1,
          'ai_gen_limit': 1,
          'ai_gen_remaining': 0,
          'daily_exam_used': 2,
          'daily_exam_limit': 2,
          'daily_exam_remaining': 0,
          'daily_exam_day': '2026-12-27',
          'allowed_ai_paper_ids': ['celst-ai-own'],
        },
      });
      expect(free.isProActive, isFalse);
      expect(free.canGenerateAiPaper, isFalse);
      expect(free.hasDailyExamRemaining, isFalse);
      expect(free.canAccessPaperId('2026-A'), isTrue);
      expect(free.canAccessPaperId('2026-B'), isTrue);
      expect(free.canAccessPaperId('celst-ai-own'), isTrue);
      expect(free.canAccessPaperId('2026-C'), isFalse);
      expect(free.canAccessPaperId('2025-A'), isFalse);

      final freeMissingRemainingUsed = UserAccount.fromJson({
        'user_id': '10000004',
        'username': 'MissingRemUsed',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 1,
          'ai_gen_limit': 1,
          'ai_gen_remaining': null,
        },
      });
      expect(freeMissingRemainingUsed.canGenerateAiPaper, isFalse);

      final freeMissingRemainingAndLimitUsed = UserAccount.fromJson({
        'user_id': '10000005',
        'username': 'MissingRemLimitUsed',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 1,
          'ai_gen_limit': null,
          'ai_gen_remaining': null,
        },
      });
      expect(freeMissingRemainingAndLimitUsed.canGenerateAiPaper, isFalse);

      final freeMissingRemainingFresh = UserAccount.fromJson({
        'user_id': '10000006',
        'username': 'MissingRemFresh',
        'is_pro': false,
        'pro_permanent': false,
        'pro_status': 'free',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 0,
          'ai_gen_limit': 1,
          'ai_gen_remaining': null,
        },
      });
      expect(freeMissingRemainingFresh.canGenerateAiPaper, isTrue);

      final proUsedHigh = UserAccount.fromJson({
        'user_id': '10000007',
        'username': 'ProHigh',
        'is_pro': true,
        'pro_permanent': false,
        'pro_status': 'active',
        'created_at': 1760000000,
        'quota': {
          'free_real_papers': ['2026-A', '2026-B'],
          'ai_gen_used': 99,
          'ai_gen_limit': null,
          'ai_gen_remaining': null,
        },
      });
      expect(proUsedHigh.canGenerateAiPaper, isTrue);
    });

    test('AuthController redeemProCode and startExamAttempt update state and surface 403 code', () async {
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/account/pro/redeem') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          expect(body['code'], 'Premium-ABCD-EFGH-JKLM');
          return http.Response(
            jsonEncode({
              'ok': true,
              'duration_days': 30,
              'pro_expires_at': 1762592000,
              'previous_expires_at': 1760000000,
              'stacked': true,
              'user': {
                'user_id': '10000003',
                'username': 'Student',
                'email': 'student@example.com',
                'is_pro': true,
                'pro_permanent': false,
                'pro_expires_at': 1762592000,
                'pro_status': 'active',
                'created_at': 1760000000,
                'quota': {
                  'free_real_papers': ['2026-A', '2026-B'],
                  'ai_gen_used': 1,
                  'ai_gen_limit': null,
                  'ai_gen_remaining': null,
                  'daily_exam_used': 2,
                  'daily_exam_limit': null,
                  'daily_exam_remaining': null,
                  'daily_exam_day': '2026-12-27',
                  'allowed_ai_paper_ids': ['celst-ai-own'],
                },
              },
            }),
            200,
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/account/exam/start') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '今日次数已用完',
              'code': 'pro_required_daily_limit',
            }),
            403,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      final res = await auth.redeemProCode('Premium-ABCD-EFGH-JKLM');
      expect(res.durationDays, 30);
      expect(res.stacked, isTrue);
      expect(res.previousExpiresAt, 1760000000);
      expect(auth.user?.isProActive, isTrue);
      expect(auth.user?.proStatus, 'active');

      await expectLater(
        () => auth.startExamAttempt('2026-A'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 403)
              .having((e) => e.code, 'code', 'pro_required_daily_limit'),
        ),
      );
    });

    test('AuthController sendEmailCode tracks 60s resend cooldown and syncs 429 retry_after', () async {
      var callCount = 0;
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/auth/email/send-code') {
          callCount++;
          if (callCount == 1) {
            return http.Response(
              jsonEncode({'ok': true, 'expires_in': 1800, 'resend_cooldown': 60}),
              200,
            );
          }
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '发送太频繁，请 42 秒后再试',
              'retry_after': 42,
            }),
            429,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      expect(auth.emailCodeCooldownRemaining('bind_signup'), 0);

      final cd = await auth.sendEmailCode(
        email: 'user@example.com',
        purpose: 'bind_signup',
      );
      expect(cd, 60);

      final now = DateTime.now();
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', now: now),
        inInclusiveRange(58, 60),
      );
      expect(
        auth.emailCodeCooldownRemaining(
          'bind_signup',
          now: now.add(const Duration(seconds: 61)),
        ),
        0,
      );

      await expectLater(
        () => auth.sendEmailCode(
          email: 'user@example.com',
          purpose: 'reset_password',
        ),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 429)
              .having((e) => e.retryAfter, 'retryAfter', 42),
        ),
      );
      expect(
        auth.emailCodeCooldownRemaining('reset_password'),
        inInclusiveRange(40, 42),
      );
    });

    test('AuthController sendEmailCode never activates cooldown on 409/403 and isolates cooldown per email', () async {
      final client = MockClient((req) async {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        final em = (body['email'] ?? '').toString().toLowerCase();
        if (em == 'taken@example.com') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '该邮箱已被其他账号绑定',
              'code': 'email_taken',
              'field': 'email',
              'retry_after': 60,
            }),
            409,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (em == 'blocked@example.com') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '该邮箱已停用',
              'code': 'email_blacklisted',
              'retry_after': 60,
            }),
            403,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response(
          jsonEncode({'ok': true, 'expires_in': 1800, 'resend_cooldown': 60}),
          200,
        );
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      await expectLater(
        () => auth.sendEmailCode(
          email: 'taken@example.com',
          purpose: 'bind_signup',
        ),
        throwsA(isA<AuthApiException>().having((e) => e.statusCode, 'statusCode', 409)),
      );
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', email: 'taken@example.com'),
        0,
      );
      expect(auth.emailCodeCooldownRemaining('bind_signup'), 0);

      await expectLater(
        () => auth.sendEmailCode(
          email: 'blocked@example.com',
          purpose: 'bind_signup',
        ),
        throwsA(isA<AuthApiException>().having((e) => e.statusCode, 'statusCode', 403)),
      );
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', email: 'blocked@example.com'),
        0,
      );

      // Sending for a@example.com activates cooldown only for a@example.com.
      await auth.sendEmailCode(
        email: 'a@example.com',
        purpose: 'bind_signup',
      );
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', email: 'a@example.com'),
        inInclusiveRange(58, 60),
      );
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', email: 'b@example.com'),
        0,
      );

      await auth.logout();
      expect(
        auth.emailCodeCooldownRemaining('bind_signup', email: 'a@example.com'),
        0,
      );
    });

    test('AuthController sendEmailCode reports client_platform and native platform headers', () async {
      final cases = <(TargetPlatform, String, String)>[
        (TargetPlatform.android, 'android', 'Android'),
        (TargetPlatform.iOS, 'ios', 'iOS'),
        (TargetPlatform.macOS, 'macos', 'MacOS'),
        (TargetPlatform.windows, 'windows', 'Windows'),
        (TargetPlatform.linux, 'linux', 'Linux'),
      ];
      for (final (targetPlatform, expectedPlatform, expectedLabel) in cases) {
        Map<String, dynamic>? capturedBody;
        Map<String, String>? capturedHeaders;
        final client = MockClient((req) async {
          capturedBody = jsonDecode(req.body) as Map<String, dynamic>;
          capturedHeaders = Map<String, String>.from(req.headers);
          return http.Response(
            jsonEncode({'ok': true, 'expires_in': 1800, 'resend_cooldown': 60}),
            200,
          );
        });
        final auth = AuthController(
          apiBaseUrlProvider: () => 'https://api.opencelst.cv',
          client: client,
        );
        debugDefaultTargetPlatformOverride = targetPlatform;
        try {
          await auth.sendEmailCode(
            email: 'user@example.com',
            purpose: 'bind_signup',
          );
        } finally {
          debugDefaultTargetPlatformOverride = null;
          auth.dispose();
        }
        expect(capturedBody?['client_platform'], expectedPlatform);
        expect(capturedHeaders?['X-OpenCELST-Platform'], expectedPlatform);
        expect(
          capturedHeaders?['User-Agent'],
          'OpenCELST/${AuthController.clientAppVersion} ($expectedLabel)',
        );
      }
    });

    test('AuthController deleteAccount sends password and email_code, clears local state, and surfaces 400', () async {
      SharedPreferences.setMockInitialValues({
        'oc_exam_history_v1_12345678': '[{"id":"r1"}]',
      });
      Map<String, dynamic>? lastDeleteBody;
      var shouldFail = true;
      final client = MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'Alice',
                'email': 'alice@example.com',
                'avatar_initial': 'A',
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/account/delete') {
          lastDeleteBody = jsonDecode(req.body) as Map<String, dynamic>;
          if (shouldFail) {
            return http.Response(
              jsonEncode({'ok': false, 'error': '验证码不正确'}),
              400,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(
            jsonEncode({'ok': true, 'deleted': true}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      await auth.refreshMe();
      expect(auth.isAuthenticated, isTrue);

      await expectLater(
        () => auth.deleteAccount(password: 'secret1', emailCode: '111111'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 400)
              .having((e) => e.message, 'message', '验证码不正确'),
        ),
      );
      expect(auth.isAuthenticated, isTrue);
      expect(lastDeleteBody?['password'], 'secret1');
      expect(lastDeleteBody?['email_code'], '111111');

      shouldFail = false;
      await auth.deleteAccount(password: 'secret1', emailCode: '654321');
      expect(auth.isAuthenticated, isFalse);
      expect(auth.user, isNull);
      expect(lastDeleteBody?['email_code'], '654321');
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('oc_exam_history_v1_12345678'), isNull);
    });

    test('AuthController unbindEmail sends purpose unbind_email OTP, surfaces 400, and clears email on success', () async {
      String? lastSendPurpose;
      Map<String, dynamic>? lastUnbindBody;
      var shouldFail = true;
      final client = MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'Alice',
                'email': 'alice@example.com',
                'email_bound_at': 1760000000,
                'email_rebind_available_at': 1761296000,
                'avatar_initial': 'A',
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/auth/email/send-code') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          lastSendPurpose = body['purpose']?.toString();
          return http.Response(
            jsonEncode({'ok': true, 'expires_in': 1800, 'resend_cooldown': 60}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/account/email/unbind') {
          lastUnbindBody = jsonDecode(req.body) as Map<String, dynamic>;
          if (shouldFail) {
            return http.Response(
              jsonEncode({'ok': false, 'error': '验证码不正确'}),
              400,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(
            jsonEncode({
              'ok': true,
              'user': {
                'user_id': '12345678',
                'username': 'Alice',
                'email': null,
                'email_bound_at': 1760000000,
                'email_rebind_available_at': 1761296000,
                'avatar_initial': 'A',
                'created_at': 1760000000,
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);
      await auth.refreshMe();
      expect(auth.user?.hasEmail, isTrue);

      await auth.sendEmailCode(
        email: 'alice@example.com',
        purpose: 'unbind_email',
      );
      expect(lastSendPurpose, 'unbind_email');
      expect(auth.emailCodeCooldownRemaining('unbind_email'), inInclusiveRange(58, 60));

      await expectLater(
        () => auth.unbindEmail(code: '111111'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 400)
              .having((e) => e.message, 'message', '验证码不正确'),
        ),
      );
      expect(auth.user?.hasEmail, isTrue);
      expect(lastUnbindBody?['code'], '111111');

      shouldFail = false;
      final updated = await auth.unbindEmail(code: '654321');
      expect(updated.hasEmail, isFalse);
      expect(auth.user?.email, isNull);
      expect(auth.emailCodeCooldownRemaining('unbind_email'), 0);
      expect(lastUnbindBody?['code'], '654321');
    });

    test('UserAccount parses email_bound_at_signup and cooldown status accurately', () {
      final futureAvail = DateTime.now().millisecondsSinceEpoch ~/ 1000 + 15 * 86400;
      final signupUser = UserAccount.fromJson({
        'user_id': '10003001',
        'username': 'SignupBound',
        'email': 'signup@example.com',
        'email_bound_at': 1760000000,
        'email_bound_at_signup': true,
        'email_rebind_available_at': null,
        'email_change_count': 0,
        'email_free_changes_remaining': 1,
        'created_at': 1760000000,
      });
      expect(signupUser.emailBoundAtSignup, isTrue);
      expect(signupUser.emailFreeChangesRemaining, 1);
      expect(signupUser.canRebindEmail, isTrue);
      expect(signupUser.isEmailInCooldown, isFalse);
      expect(signupUser.toJson()['email_bound_at_signup'], isTrue);

      final postBindUser = UserAccount.fromJson({
        'user_id': '10003002',
        'username': 'PostBind',
        'email': 'late@example.com',
        'email_bound_at': futureAvail - 15 * 86400,
        'email_bound_at_signup': false,
        'email_rebind_available_at': futureAvail,
        'email_change_count': 0,
        'created_at': futureAvail - 20 * 86400,
      });
      expect(postBindUser.emailBoundAtSignup, isFalse);
      expect(postBindUser.emailFreeChangesRemaining, 0);
      expect(postBindUser.canRebindEmail, isFalse);
      expect(postBindUser.isEmailInCooldown, isTrue);
      expect(postBindUser.toJson()['email_bound_at_signup'], isFalse);
    });

    test('AuthController register surfaces exact 409 conflict reason and hides raw 502', () async {
      var mode = '409_json';
      final client = MockClient((req) async {
        if (req.method == 'GET' && req.url.path == '/api/auth/challenge') {
          return http.Response(
            jsonEncode({'ok': true, 'challenge': 'test-ch', 'difficulty': 1}),
            200,
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/auth/register') {
          if (mode == '409_json') {
            return http.Response(
              jsonEncode({
                'ok': false,
                'error': '该用户名已被使用，请换一个昵称',
                'field': 'username',
              }),
              409,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (mode == '409_plain') {
            return http.Response('Conflict', 409);
          }
          return http.Response('<html>Bad Gateway 502</html>', 502);
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      await expectLater(
        () => auth.register(username: 'Alice', password: 'password1'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 409)
              .having((e) => e.message, 'message', '该用户名已被使用，请换一个昵称'),
        ),
      );

      mode = '409_plain';
      await expectLater(
        () => auth.register(username: 'Alice', password: 'password1'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 409)
              .having((e) => e.message, 'message', '用户名或邮箱已被占用，请更换后重试'),
        ),
      );

      mode = '502_html';
      await expectLater(
        () => auth.register(username: 'Alice', password: 'password1'),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 502)
              .having((e) => e.message, 'message', '服务响应异常，请稍后重试')
              .having((e) => e.message.contains('502'), 'contains 502', isFalse),
        ),
      );
    });

    test('AuthController captcha, slider verification, and risk-triggered login exception', () async {
      const tinyPngB64 =
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
      Map<String, dynamic>? lastRegisterBody;
      Map<String, dynamic>? lastLoginBody;
      Map<String, dynamic>? lastResetBody;
      Map<String, dynamic>? lastVerifyBody;

      final client = MockClient((req) async {
        if (req.method == 'GET' && req.url.path == '/api/auth/captcha') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'captcha_token': 'cap.1.2.3.4',
              'image_b64': tinyPngB64,
              'expires_in': 300,
              'length': 4,
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' &&
            req.url.path == '/api/auth/human-verify/challenge') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'hv_token': 'hvch.1.login.720.abc.sig',
              'target_ratio': 0.72,
              'tolerance': 0.065,
              'min_ms': 180,
              'expires_in': 300,
              'purpose': req.url.queryParameters['purpose'] ?? 'login',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' &&
            req.url.path == '/api/auth/human-verify/verify') {
          lastVerifyBody =
              jsonDecode(req.body) as Map<String, dynamic>;
          return http.Response(
            jsonEncode({
              'ok': true,
              'human_token': 'hvpass.1.login.xyz.sig',
              'expires_in': 300,
              'purpose': 'login',
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/auth/risk-status') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'scene': 'login',
              'require_human_verify': true,
              'require_graphic_captcha': false,
              'risk_score': 50,
              'risk_level': 'medium',
              'risk_reasons': ['frequent_logout'],
              'risk_summary': '检测到短时间内多次退出登录，请先完成人机验证',
              'human_challenge': {
                'hv_token': 'hvch.1.login.700.r.s',
                'target_ratio': 0.70,
                'tolerance': 0.065,
                'min_ms': 180,
                'expires_in': 300,
                'purpose': 'login',
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/auth/login') {
          lastLoginBody =
              jsonDecode(req.body) as Map<String, dynamic>;
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '检测到短时间内多次退出登录，请先完成人机验证',
              'code': 'human_verification_required',
              'require_human_verify': true,
              'risk_reasons': ['frequent_logout'],
              'risk_summary': '检测到短时间内多次退出登录，请先完成人机验证',
              'human_challenge': {
                'hv_token': 'hvch.1.login.750.r.s',
                'target_ratio': 0.75,
                'purpose': 'login',
              },
            }),
            403,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/auth/password-reset') {
          lastResetBody =
              jsonDecode(req.body) as Map<String, dynamic>;
          return http.Response(
            jsonEncode({'ok': true}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/auth/challenge') {
          return http.Response(
            jsonEncode({'ok': true, 'challenge': 'test-ch', 'difficulty': 1}),
            200,
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/auth/register') {
          lastRegisterBody =
              jsonDecode(req.body) as Map<String, dynamic>;
          return http.Response(
            jsonEncode({
              'ok': true,
              'token': 'tok-123',
              'user': {
                'user_id': '10002026',
                'username': 'Alice',
                'avatar_initial': 'A',
              },
            }),
            201,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });

      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      final cap = await auth.fetchGraphicCaptcha(isDark: true);
      expect(cap.token, 'cap.1.2.3.4');
      expect(cap.length, 4);
      expect(cap.imageBytes, isNotEmpty);

      final ch = await auth.fetchHumanVerifyChallenge(purpose: 'login');
      expect(ch.hvToken, 'hvch.1.login.720.abc.sig');
      expect(ch.targetRatio, closeTo(0.72, 0.001));

      final hv = await auth.verifyHumanSlider(
        hvToken: ch.hvToken,
        position: 0.72,
        durationMs: 420,
        trail: const [
          [0, 0.0],
          [140, 0.25],
          [280, 0.55],
          [420, 0.72],
        ],
      );
      expect(hv.humanToken, 'hvpass.1.login.xyz.sig');
      expect(lastVerifyBody?['hv_token'], ch.hvToken);

      final risk = await auth.fetchRiskStatus(scene: 'login');
      expect(risk.requireHumanVerify, isTrue);
      expect(risk.riskReasons, contains('frequent_logout'));
      expect(risk.humanChallenge?.hvToken, 'hvch.1.login.700.r.s');

      await expectLater(
        () => auth.login(
          'Alice',
          'password1',
          captchaToken: cap.token,
          captchaCode: 'ab23',
        ),
        throwsA(
          isA<AuthApiException>()
              .having((e) => e.statusCode, 'statusCode', 403)
              .having((e) => e.code, 'code', 'human_verification_required')
              .having((e) => e.requireHumanVerify, 'requireHumanVerify', isTrue)
              .having((e) => e.riskReasons, 'riskReasons', contains('frequent_logout'))
              .having((e) => e.humanChallenge?.hvToken, 'hvToken', 'hvch.1.login.750.r.s'),
        ),
      );
      expect(lastLoginBody?['captcha_token'], 'cap.1.2.3.4');
      expect(lastLoginBody?['captcha_code'], 'AB23');

      await auth.resetPassword(
        email: 'alice@example.com',
        code: '123456',
        newPassword: 'password2',
        captchaToken: cap.token,
        captchaCode: 'k7m4',
        humanToken: hv.humanToken,
      );
      expect(lastResetBody?['captcha_token'], 'cap.1.2.3.4');
      expect(lastResetBody?['captcha_code'], 'K7M4');
      expect(lastResetBody?['human_token'], 'hvpass.1.login.xyz.sig');

      final user = await auth.register(
        username: 'Alice',
        password: 'password1',
        captchaToken: cap.token,
        captchaCode: 'ab23',
        humanToken: hv.humanToken,
      );
      expect(user.userId, '10002026');
      expect(lastRegisterBody?['captcha_token'], 'cap.1.2.3.4');
      expect(lastRegisterBody?['captcha_code'], 'AB23');
      expect(lastRegisterBody?['human_token'], 'hvpass.1.login.xyz.sig');
    });

    test('AiPaperService throws AiProRequiredException on HTTP 403 without falling back to local LLM', () async {
      final client = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '非 Pro 账号仅支持 1 次 AI 生成模拟卷',
              'code': 'pro_required_ai_gen',
            }),
            403,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('unexpected', 500);
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      await svc.saveConfig(const AiPaperConfig(
        apiBaseUrl: 'https://api.opencelst.cv',
        sparkApiKey: 'should-not-be-called',
      ));

      await expectLater(
        () => svc.generatePaper(),
        throwsA(
          isA<AiProRequiredException>()
              .having((e) => e.code, 'code', 'pro_required_ai_gen'),
        ),
      );
    });

    test('AiPaperService defaults to api.opencelst.cv and VideoSourceResolver shares default', () async {
      SharedPreferences.setMockInitialValues({});
      Uri? capturedUri;
      final client = MockClient((req) async {
        capturedUri = req.url;
        return http.Response(
          jsonEncode({'detail': '服务器当前出卷任务较忙，请稍后重试'}),
          503,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });

      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      expect(svc.config.apiBaseUrl, 'https://api.opencelst.cv');
      expect(svc.config.hasBackendServer, isTrue);
      expect(svc.hasAnyEngine, isTrue);
      expect(VideoSourceResolver.defaultBackendBaseUrl, 'https://api.opencelst.cv');

      final events = <AiGenerationProgress>[];
      await expectLater(
        () => svc.generatePaper(onProgress: events.add),
        throwsA(
          isA<StateError>().having(
            (e) => e.message,
            'message',
            allOf(
              contains('HTTP 503: 服务器当前出卷任务较忙，请稍后重试'),
              isNot(contains('Bad state:')),
              isNot(contains('所有出卷引擎均失败')),
            ),
          ),
        ),
      );
      expect(
        capturedUri.toString(),
        'https://api.opencelst.cv/api/generate-paper/jobs',
      );
      expect(events, isNotEmpty);
      expect(events.last.failed, isTrue);
      expect(events.last.engineLabel, '云端实时进度');
      expect(events.last.engineLabel, isNot('未配置引擎'));
    });

    test('AiPaperService loadConfig recovers empty apiBaseUrl without local engines', () async {
      SharedPreferences.setMockInitialValues({
        'opencelst_ai_paper_cfg_v1': jsonEncode({'apiBaseUrl': ''}),
      });
      final recovered = AiPaperService(XfKeyPool());
      await recovered.loadConfig();
      expect(recovered.config.apiBaseUrl, 'https://api.opencelst.cv');
      expect(recovered.config.hasBackendServer, isTrue);

      SharedPreferences.setMockInitialValues({
        'opencelst_ai_paper_cfg_v1': jsonEncode({
          'apiBaseUrl': '',
          'sparkApiKey': 'ak-local-only',
        }),
      });
      final localOnly = AiPaperService(XfKeyPool());
      await localOnly.loadConfig();
      expect(localOnly.config.apiBaseUrl, isEmpty);
      expect(localOnly.config.hasSpark, isTrue);
    });

    test('AiPaperService reports truthful error when explicitly unconfigured', () async {
      SharedPreferences.setMockInitialValues({});
      final svc = AiPaperService(XfKeyPool());
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: ''));
      final events = <AiGenerationProgress>[];
      await expectLater(
        () => svc.generatePaper(onProgress: events.add),
        throwsA(
          isA<StateError>().having(
            (e) => e.message,
            'message',
            allOf(
              contains('AI_API_BASE_URL'),
              isNot(contains('暂不可用')),
            ),
          ),
        ),
      );
      expect(events, isNotEmpty);
      expect(events.last.failed, isTrue);
      expect(events.last.engineLabel, '未配置引擎');
      expect(events.last.errorMessage, contains('AI_API_BASE_URL'));
      expect(events.last.errorMessage, isNot(contains('暂不可用')));
    });

    test('AiPaperService summarizes HTML gateway errors without raw markup', () async {
      SharedPreferences.setMockInitialValues({});
      final client = MockClient((req) async {
        return http.Response(
          '<!DOCTYPE html><html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>',
          502,
          headers: const {'content-type': 'text/html; charset=utf-8'},
        );
      });
      final svc = AiPaperService(
        XfKeyPool(),
        httpClient: client,
        pollInterval: Duration.zero,
      );
      final events = <AiGenerationProgress>[];
      await expectLater(
        () => svc.generatePaper(onProgress: events.add),
        throwsA(
          isA<StateError>().having(
            (e) => e.message,
            'message',
            allOf(
              contains('HTTP 502'),
              contains('502 Bad Gateway'),
              isNot(contains('<html')),
              isNot(contains('Bad state:')),
            ),
          ),
        ),
      );
      expect(events.last.failed, isTrue);
      expect(events.last.engineLabel, '云端实时进度');
    });
  });

  group('Section training & exam history store', () {
    test('ExamSection parsing and section-only ZIP import work cleanly', () {
      expect(ExamSection.fromCode('part_a'), ExamSection.partA);
      expect(ExamSection.fromCode('part_b'), ExamSection.partB);
      expect(ExamSection.fromCode('part_c'), ExamSection.partC);
      expect(ExamSection.fromCode('unknown'), ExamSection.full);
      expect(ExamSection.partA.isSectionTraining, isTrue);
      expect(ExamSection.full.isSectionTraining, isFalse);

      final archive = Archive();
      final manifest = jsonEncode({
        'section': 'part_a',
        'id': 'sec-a-test',
        'title': 'Part A 朗读专项',
        'partA': {
          'title': 'Part A',
          'fullScore': 20,
          'modelAudio': 'media/partA/audio.mp3',
          'text': 'Morning light shines gently over the quiet mountain lake.',
        },
      });
      final manifestBytes = utf8.encode(manifest);
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final audioBytes = Uint8List.fromList(List.filled(2048, 7));
      archive.addFile(ArchiveFile('media/partA/audio.mp3', audioBytes.length, audioBytes));
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final paper = PaperRepository.importFromZipBytes(zipBytes, fileName: 'sec_a.zip');
      expect(paper.section, 'part_a');
      expect(paper.partA.text, contains('Morning light'));
    });

    test('AiGenerationProgress.initial returns section-scoped steps', () {
      final pA = AiGenerationProgress.initial(section: ExamSection.partA);
      expect(pA.steps.length, 5);
      expect(pA.steps.any((s) => s.label.contains('全卷')), isFalse);
      expect(pA.steps.any((s) => s.label.contains('Part B/C')), isFalse);

      final pB = AiGenerationProgress.initial(section: ExamSection.partB);
      expect(pB.steps.length, 4);
      expect(pB.steps.any((s) => s.label.contains('Part A')), isFalse);
      expect(pB.steps.any((s) => s.label.contains('Part C')), isFalse);

      final pC = AiGenerationProgress.initial(section: ExamSection.partC);
      expect(pC.steps.length, 4);
      expect(pC.steps.any((s) => s.label.contains('Part A')), isFalse);
      expect(pC.steps.any((s) => s.label.contains('Part B')), isFalse);
    });

    test('AiPaperService.generatePaper scopes request and progress to requested section', () async {
      SharedPreferences.setMockInitialValues({});
      String? postedSection;
      final failClient = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          final body = jsonDecode(req.body) as Map<String, dynamic>;
          postedSection = body['section']?.toString();
          return http.Response(
            jsonEncode({'error': 'boom'}),
            500,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('not found', 404);
      });
      final failSvc = AiPaperService(
        XfKeyPool(),
        httpClient: failClient,
        pollInterval: Duration.zero,
      );
      await failSvc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));
      final failEvents = <AiGenerationProgress>[];
      await expectLater(
        () => failSvc.generatePaper(
          section: ExamSection.partA,
          onProgress: failEvents.add,
        ),
        throwsA(isA<StateError>()),
      );
      expect(postedSection, 'part_a');
      expect(failEvents, isNotEmpty);
      expect(failEvents.last.failed, isTrue);
      expect(failEvents.last.steps.length, 5);
      expect(failEvents.last.steps.any((s) => s.label.contains('全卷')), isFalse);
      expect(failEvents.last.steps.any((s) => s.label.contains('Part B/C')), isFalse);

      final archive = Archive();
      final manifestBytes = utf8.encode(jsonEncode({
        'section': 'part_a',
        'id': 'sec-a-srv',
        'title': 'Part A 模仿朗读 · 海岸',
        'partA': {
          'title': 'Part A',
          'fullScore': 20,
          'modelAudio': 'media/partA/audio.mp3',
          'text': 'Morning light shines gently over the quiet mountain lake.',
        },
      }));
      archive.addFile(ArchiveFile('manifest.json', manifestBytes.length, manifestBytes));
      final audioBytes = Uint8List.fromList(List.filled(2048, 9));
      archive.addFile(ArchiveFile('media/partA/audio.mp3', audioBytes.length, audioBytes));
      final zipBytes = Uint8List.fromList(ZipEncoder().encode(archive));

      final okClient = MockClient((req) async {
        if (req.method == 'POST' && req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-sec-a',
              'section': 'part_a',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '完成',
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 高清视频片段', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制 Part A 朗读短文', 'status': 'done', 'detail': ''},
                {'key': 'contract_check', 'label': '校验短文结构与词数', 'status': 'done', 'detail': ''},
                {'key': 'part_a_audio', 'label': '合成 Part A 朗读与字幕时间轴', 'status': 'done', 'detail': ''},
                {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'done', 'detail': ''},
              ],
            }),
            202,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-sec-a') {
          return http.Response(
            jsonEncode({
              'job_id': 'job-sec-a',
              'section': 'part_a',
              'status': 'succeeded',
              'progress': 100,
              'current_step': 'zip_verify',
              'message': '完成',
              'steps': [
                {'key': 'video_clips', 'label': '抓取 Part A 高清视频片段', 'status': 'done', 'detail': ''},
                {'key': 'llm_script', 'label': 'AI 命制 Part A 朗读短文', 'status': 'done', 'detail': ''},
                {'key': 'contract_check', 'label': '校验短文结构与词数', 'status': 'done', 'detail': ''},
                {'key': 'part_a_audio', 'label': '合成 Part A 朗读与字幕时间轴', 'status': 'done', 'detail': ''},
                {'key': 'zip_verify', 'label': '封装校验标准 .zip 题包', 'status': 'done', 'detail': ''},
              ],
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.method == 'GET' && req.url.path == '/api/generate-paper/jobs/job-sec-a/download') {
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {'content-type': 'application/zip'},
          );
        }
        return http.Response('not found', 404);
      });
      final okSvc = AiPaperService(
        XfKeyPool(),
        httpClient: okClient,
        pollInterval: Duration.zero,
      );
      await okSvc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));
      final paper = await okSvc.generatePaper(section: ExamSection.partA);
      expect(paper.section, 'part_a');
      expect(paper.id, 'sec-a-srv');
    });

    test('AuthController.apiBaseUrl normalizes trailing slashes, /api suffix, and invalid URLs', () {
      var current = 'https://api.opencelst.cv///';
      final auth = AuthController(apiBaseUrlProvider: () => current);
      addTearDown(auth.dispose);

      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = 'https://api.opencelst.cv/api';
      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = 'https://api.opencelst.cv/api/';
      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = '';
      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = 'not-a-url';
      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = 'ftp://api.opencelst.cv';
      expect(auth.apiBaseUrl, 'https://api.opencelst.cv');

      current = 'http://127.0.0.1:8000/';
      expect(auth.apiBaseUrl, 'http://127.0.0.1:8000');
    });

    test('resolveAvatarUrl upgrades http and relative paths safely', () {
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
      );
      addTearDown(auth.dispose);
      expect(
        auth.resolveAvatarUrl('/api/account/avatar/12345678?v=2'),
        'https://api.opencelst.cv/api/account/avatar/12345678?v=2',
      );
      expect(
        auth.resolveAvatarUrl('http://api.opencelst.cv/api/account/avatar/12345678?v=2'),
        'https://api.opencelst.cv/api/account/avatar/12345678?v=2',
      );
      expect(
        auth.resolveAvatarUrl('http://127.0.0.1:8000/api/account/avatar/12345678?v=3'),
        'https://api.opencelst.cv/api/account/avatar/12345678?v=3',
      );
      expect(auth.resolveAvatarUrl(''), isNull);
      expect(auth.resolveAvatarUrl(null), isNull);
    });

    test('ExamHistoryStore records, computes summary stats, and deletes entries', () async {
      SharedPreferences.setMockInitialValues({});
      final store = ExamHistoryStore();
      await store.bindUser('12345678', syncRemote: false);
      expect(store.entries, isEmpty);

      final now = DateTime.now();
      await store.recordExam(ExamRecord(
        id: 'rec-full-1',
        section: ExamSection.full,
        paperId: '2026-A',
        paperTitle: '2026年 A卷',
        candidateNo: '12345678',
        finishedAt: now.subtract(const Duration(days: 1)),
        elapsedMs: 1200000,
        partA: const PartAResult(score20: 18, accuracy: 90, fluency: 88, integrity: 95),
        partBQuestions: const [
          OpenQuestionResult(
            label: '三问1',
            prompt: 'p',
            transcript: 't',
            score: 12,
            fullScore: 16,
          ),
        ],
        partC: const OpenQuestionResult(
          label: 'Part C',
          prompt: 'p',
          transcript: 't',
          score: 12,
          fullScore: 24,
        ),
      ));
      await store.recordExam(ExamRecord(
        id: 'rec-sec-a',
        section: ExamSection.partA,
        paperId: '2026-B',
        paperTitle: '2026年 B卷',
        candidateNo: '12345678',
        finishedAt: now,
        elapsedMs: 180000,
        partA: const PartAResult(score20: 19, accuracy: 94, fluency: 92, integrity: 98),
        partBQuestions: const [],
        partC: const OpenQuestionResult(
          label: 'Part C',
          prompt: '',
          transcript: '',
          score: 0,
          fullScore: 24,
        ),
      ));

      expect(store.entries.length, 2);
      final stats = store.summary;
      expect(stats.totalCount, 2);
      expect(stats.fullCount, 1);
      expect(stats.partACount, 1);
      expect(stats.weakestSection, ExamSection.partC);
      expect(stats.streakDays, greaterThanOrEqualTo(1));

      await store.deleteEntry('rec-sec-a');
      expect(store.entries.length, 1);
      expect(store.entries.first.id, 'rec-full-1');
    });
  });

  group('App version helpers and release check API', () {
    test('formatAppVersionLabel and compareAppVersions handle semver, prerelease, and builds', () {
      expect(formatAppVersionLabel(version: '0.0.1', buildNumber: 1), 'v0.0.1');
      expect(
        formatAppVersionLabel(version: '0.0.1', buildNumber: 42),
        'v0.0.1',
      );
      expect(
        formatAppVersionLabel(version: 'v1.2.0', buildNumber: 10),
        'v1.2.0',
      );

      expect(
        compareAppVersions(
          currentVersion: '0.0.1',
          currentBuild: 5,
          latestVersion: '0.0.1',
          latestBuild: 5,
        ),
        0,
      );
      expect(
        hasNewerVersion(
          currentVersion: '0.0.1',
          currentBuild: 5,
          latestVersion: '0.0.1',
          latestBuild: 6,
        ),
        isTrue,
      );
      expect(
        hasNewerVersion(
          currentVersion: '0.0.1',
          currentBuild: 10,
          latestVersion: '0.0.2',
          latestBuild: 1,
        ),
        isTrue,
      );
      expect(
        hasNewerVersion(
          currentVersion: '0.1.0-alpha',
          currentBuild: 1,
          latestVersion: '0.1.0',
          latestBuild: 1,
        ),
        isTrue,
      );
      expect(
        hasNewerVersion(
          currentVersion: '0.1.0',
          currentBuild: 1,
          latestVersion: '0.1.0-alpha',
          latestBuild: 2,
        ),
        isFalse,
      );
      expect(
        hasNewerVersion(
          currentVersion: '0.1.0-alpha.2',
          currentBuild: 1,
          latestVersion: '0.1.0-alpha.10',
          latestBuild: 1,
        ),
        isTrue,
      );
    });

    test('Build-ID parsing, cross-channel comparison, and track isolation work as expected', () async {
      expect(parseBuildId('P20261229150000')?.isPreview, isTrue);
      expect(parseBuildId('R20261229100000')?.isStable, isTrue);
      expect(parseBuildId('R202612291000')?.digits, '202612291000');
      expect(parseBuildId('X20261229100000'), isNull);
      expect(parseBuildId('P20261229'), isNull);

      expect(compareBuildIds('P20261229150000', 'R20261229100000'), greaterThan(0));
      expect(compareBuildIds('P20261229080000', 'R20261229100000'), lessThan(0));
      expect(compareBuildIds('R20261229100000', 'P202612291000'), greaterThan(0));
      expect(compareBuildIds('R202612291000', 'P20261229095959'), greaterThan(0));
      expect(compareBuildIds('bad', 'alsobad'), 0);
      expect(compareBuildIds('P20261229150000', 'bad'), greaterThan(0));

      expect(isNewerBuildId('P20261229150000', 'R20261229100000'), isTrue);
      expect(isNewerBuildId('P20261229080000', 'R20261229100000'), isFalse);
      expect(isNewerBuildId('bad', 'R20261229100000'), isFalse);

      // Stable -> newer Alpha
      expect(
        hasNewerVersion(
          currentVersion: '1.0.0',
          currentBuild: 200,
          latestVersion: '1.0.0-alpha',
          latestBuild: 201,
          currentBuildId: 'R20261229100000',
          latestBuildId: 'P20261229150000',
        ),
        isTrue,
      );
      // Stable -> older Alpha
      expect(
        hasNewerVersion(
          currentVersion: '1.0.0',
          currentBuild: 200,
          latestVersion: '1.0.0-alpha',
          latestBuild: 199,
          currentBuildId: 'R20261229100000',
          latestBuildId: 'P20261229080000',
        ),
        isFalse,
      );
      // Alpha -> older Stable
      expect(
        hasNewerVersion(
          currentVersion: '1.0.0-alpha',
          currentBuild: 210,
          latestVersion: '1.0.0',
          latestBuild: 200,
          currentBuildId: 'P20261229150000',
          latestBuildId: 'R20261229100000',
        ),
        isFalse,
      );
      // Alpha -> newer Stable
      expect(
        hasNewerVersion(
          currentVersion: '1.0.0-alpha',
          currentBuild: 210,
          latestVersion: '1.0.0',
          latestBuild: 220,
          currentBuildId: 'P20261229150000',
          latestBuildId: 'R20261230100000',
        ),
        isTrue,
      );
      // Alpha -> newer Alpha same version
      expect(
        hasNewerVersion(
          currentVersion: '0.0.1-alpha',
          currentBuild: 210,
          latestVersion: '0.0.1-alpha',
          latestBuild: 211,
          currentBuildId: 'P20261229100000',
          latestBuildId: 'P20261229110000',
        ),
        isTrue,
      );
      // Same Build-ID
      expect(
        hasNewerVersion(
          currentVersion: '0.0.1-alpha',
          currentBuild: 210,
          latestVersion: '0.0.1-alpha',
          latestBuild: 211,
          currentBuildId: 'P20261229100000',
          latestBuildId: 'P20261229100000',
        ),
        isFalse,
      );

      final stableInfo = AppReleaseInfo.fromJson({
        'channel': 'stable',
        'version': '1.0.0',
        'build_number': 200,
        'build_id': 'R20261229100000',
        'tag_name': 'latest',
      });
      final previewInfo = AppReleaseInfo.fromJson({
        'channel': 'alpha',
        'version': '1.0.0-alpha',
        'build_number': 210,
        'build_id': 'P20261229150000',
        'tag_name': 'preview',
      });
      final mismatchedPreview = AppReleaseInfo.fromJson({
        'channel': 'preview',
        'version': '1.0.0-alpha',
        'build_number': 210,
        'build_id': 'R20261229150000',
        'tag_name': 'preview',
      });
      expect(stableInfo.buildId, 'R20261229100000');
      expect(stableInfo.matchesChannel('stable'), isTrue);
      expect(stableInfo.matchesChannel('preview'), isFalse);
      expect(previewInfo.channel, kReleaseChannelPreview);
      expect(previewInfo.matchesChannel('preview'), isTrue);
      expect(previewInfo.matchesChannel('alpha'), isTrue);
      expect(previewInfo.matchesChannel('stable'), isFalse);
      expect(mismatchedPreview.matchesChannel('preview'), isFalse);

      SharedPreferences.setMockInitialValues({});
      expect(
        await AppUpdateChannelStore.load(defaultChannel: 'stable'),
        kReleaseChannelStable,
      );
      await AppUpdateChannelStore.save('alpha');
      expect(
        await AppUpdateChannelStore.load(defaultChannel: 'stable'),
        kReleaseChannelPreview,
      );
      await AppUpdateChannelStore.save('stable');
      expect(
        await AppUpdateChannelStore.load(defaultChannel: 'preview'),
        kReleaseChannelStable,
      );
    });

    test('AppReleaseInfo.fromJson parses metadata and picks recommended download URL', () {
      final stable = AppReleaseInfo.fromJson({
        'channel': 'stable',
        'version': '1.2.3',
        'build_number': 44,
        'tag_name': 'latest',
        'name': 'OpenCELST v1.2.3',
        'published_at': '2026-12-27T08:00:00Z',
        'release_url': 'https://github.com/Yuan0-o/OpenCELST/releases/tag/latest',
        'download_page_url': 'https://opencelst.cv/download',
        'changelog_url': 'https://opencelst.cv/changelog',
        'assets': {
          'android': 'https://example.com/arm64.apk',
          'windows': 'https://example.com/setup.exe',
        },
      });
      expect(stable.version, '1.2.3');
      expect(stable.buildNumber, 44);
      expect(stable.recommendedDownloadUrl, 'https://opencelst.cv/download');
      expect(
        stable.directAssetUrlForPlatform('android'),
        'https://example.com/arm64.apk',
      );
      expect(stable.directAssetUrlForPlatform('macos'), isNull);
      expect(stable.formattedPublishedDate, isNotEmpty);

      final preview = AppReleaseInfo.fromJson({
        'channel': 'preview',
        'version': '1.3.0-alpha',
        'build_number': 50,
        'release_url': 'https://github.com/Yuan0-o/OpenCELST/releases/tag/preview',
        'download_page_url': 'https://opencelst.cv/download',
      });
      expect(
        preview.recommendedDownloadUrl,
        'https://github.com/Yuan0-o/OpenCELST/releases/tag/preview',
      );
    });

    test('AuthController.checkLatestRelease requests release endpoint and preserves auth on 503', () async {
      var callCount = 0;
      String? seenPath;
      Map<String, String>? seenQuery;
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: MockClient((req) async {
          if (req.url.path == '/api/auth/me') {
            return http.Response(
              jsonEncode({
                'ok': true,
                'user': {
                  'user_id': '12345678',
                  'username': 'Tester',
                  'avatar_initial': 'T',
                  'created_at': 1760000000,
                },
              }),
              200,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (req.url.path == '/api/community/release') {
            callCount++;
            seenPath = req.url.path;
            seenQuery = req.url.queryParameters;
            if (callCount == 1) {
              return http.Response(
                jsonEncode({
                  'ok': true,
                  'channel': 'stable',
                  'version': '0.0.2',
                  'build_number': 15,
                  'tag_name': 'latest',
                  'name': 'OpenCELST v0.0.2',
                  'published_at': '2026-12-27T08:00:00Z',
                  'release_url': 'https://github.com/Yuan0-o/OpenCELST/releases/tag/latest',
                  'download_page_url': 'https://opencelst.cv/download',
                  'changelog_url': 'https://opencelst.cv/changelog',
                  'assets': {'linux': 'https://example.com/app.AppImage'},
                }),
                200,
                headers: const {'content-type': 'application/json; charset=utf-8'},
              );
            }
            return http.Response(
              jsonEncode({'ok': false, 'error': '暂时无法获取最新版本信息，请稍后重试'}),
              503,
              headers: const {'content-type': 'application/json; charset=utf-8'},
            );
          }
          return http.Response(jsonEncode({'ok': false}), 404);
        }),
      );
      addTearDown(auth.dispose);

      await auth.refreshMe();
      expect(auth.isAuthenticated, isTrue);

      final info = await auth.checkLatestRelease(channel: 'stable', force: true);
      expect(seenPath, '/api/community/release');
      expect(seenQuery, {'channel': 'stable', 'force': '1'});
      expect(info.version, '0.0.2');
      expect(info.buildNumber, 15);

      await expectLater(
        () => auth.checkLatestRelease(channel: 'stable', force: true),
        throwsA(isA<AuthApiException>()),
      );
      expect(auth.isAuthenticated, isTrue);
    });
  });

  group('Featured theme, history archive, and invite models', () {
    test('FeaturedThemeConfig round-trips JSON, handles label fallback, and handles inactive payload', () {
      const preset = FeaturedThemeConfig.newYear2027;
      expect(preset.name, '元旦限定');
      expect(preset.displayLabel, '元旦限定');
      final parsed = FeaturedThemeConfig.fromJson(preset.toJson());
      expect(parsed, isNotNull);
      expect(parsed!.id, 'new_year_2027');
      expect(parsed.name, '元旦限定');
      expect(parsed.displayLabel, '元旦限定');
      expect(parsed.motif, 'new_year_fireworks');
      expect(parsed.light.accent, preset.light.accent);
      expect(parsed.dark.accent, preset.dark.accent);

      final labeled = FeaturedThemeConfig.fromJson({
        ...preset.toJson(),
        'name': '春节限定主题',
        'label': '春节限定',
      });
      expect(labeled, isNotNull);
      expect(labeled!.label, '春节限定');
      expect(labeled.displayLabel, '春节限定');
      expect(labeled.toJson()['label'], '春节限定');

      expect(
        FeaturedThemeConfig.fromJson({'id': 'off', 'active': false}),
        isNull,
      );
    });

    test('ThemeController defaults featuredThemeEnabled to true and persists toggle', () async {
      SharedPreferences.setMockInitialValues({});
      final ctrl = ThemeController();
      expect(ctrl.featuredThemeEnabled, isTrue);
      // Featured themes are dynamically fetched from server (never hardcoded at startup).
      expect(ctrl.activeFeaturedTheme, isNull);

      await ctrl.setFeaturedThemeEnabled(false);
      expect(ctrl.featuredThemeEnabled, isFalse);
      expect(ctrl.activeFeaturedTheme, isNull);

      final reloaded = ThemeController();
      await reloaded.load();
      expect(reloaded.featuredThemeEnabled, isFalse);
    });

    test('ThemeController updates featuredTheme displayLabel from backend response', () async {
      SharedPreferences.setMockInitialValues({});
      var currentName = '元旦限定';
      final client = MockClient((req) async {
        expect(req.url.path, '/api/theme/featured');
        return http.Response(
          jsonEncode({
            'ok': true,
            'theme': {
              ...FeaturedThemeConfig.newYear2027.toJson(),
              'name': currentName,
            },
          }),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(client.close);

      final ctrl = ThemeController(httpClient: client);
      await ctrl.refreshFeaturedTheme('https://api.opencelst.cv');
      expect(ctrl.featuredTheme?.displayLabel, '元旦限定');

      currentName = '春节限定';
      await ctrl.refreshFeaturedTheme('https://api.opencelst.cv');
      expect(ctrl.featuredTheme?.displayLabel, '春节限定');
    });

    test('CelstPalette preserves and lerps featuredFireworks config from theme', () {
      const preset = FeaturedThemeConfig.newYear2027;
      final lightPalette = CelstColors.theme(featuredTheme: preset)
          .extension<CelstPalette>()!;
      final darkPalette = CelstColors.darkTheme(featuredTheme: preset)
          .extension<CelstPalette>()!;
      expect(lightPalette.featuredFireworks, isNotNull);
      expect(lightPalette.featuredFireworks!.enabled, isTrue);
      expect(lightPalette.featuredFireworks!.maxConcurrent, 6);
      expect(lightPalette.featuredFireworks!.colors, preset.fireworks!.colors);
      expect(darkPalette.featuredFireworks, equals(preset.fireworks));

      final plainLight = CelstColors.theme().extension<CelstPalette>()!;
      expect(plainLight.featuredFireworks, isNull);
      expect(plainLight.lerp(lightPalette, 0.25).featuredFireworks, isNull);
      expect(
        plainLight.lerp(lightPalette, 0.75).featuredFireworks,
        equals(preset.fireworks),
      );
    });

    test('FeaturedThemeConfig defaults fireworks enabled from motif/effects and honors explicit false', () {
      final fromMotif = FeaturedThemeConfig.fromJson({
        'id': 'spring_fest',
        'name': '春节限定',
        'motif': 'spring_fireworks',
      });
      expect(fromMotif, isNotNull);
      expect(fromMotif!.fireworks, isNotNull);
      expect(fromMotif.fireworks!.enabled, isTrue);

      final fromEffects = FeaturedThemeConfig.fromJson({
        'id': 'gala',
        'name': '庆典限定',
        'motif': 'none',
        'effects': ['fireworks'],
      });
      expect(fromEffects, isNotNull);
      expect(fromEffects!.fireworks, isNotNull);
      expect(fromEffects.fireworks!.enabled, isTrue);

      final disabled = FeaturedThemeConfig.fromJson({
        ...FeaturedThemeConfig.newYear2027.toJson(),
        'fireworks': {'enabled': false},
      });
      expect(disabled, isNotNull);
      expect(disabled!.fireworks, isNotNull);
      expect(disabled.fireworks!.enabled, isFalse);

      final explicitEmpty = FeaturedThemeConfig.fromJson({
        'id': 'new_year_2027',
        'name': '限定',
        'motif': 'new_year_fireworks',
        'effects': <String>[],
        'background': {
          'imageLightUrl': 'https://cdn.opencelst.cv/themes/light.webp',
          'imageDarkUrl': 'http://insecure.example/bad.webp',
          'opacityLight': 0.5,
          'opacityDark': 0.4,
        },
        'particles': {
          'colors': ['#64D2FF', '#FFD60A'],
          'opacityLight': 0.6,
          'opacityDark': 0.8,
          'speed': 1.2,
        },
      });
      expect(explicitEmpty, isNotNull);
      expect(explicitEmpty!.hasExplicitEffects, isTrue);
      expect(explicitEmpty.effects, isEmpty);
      expect(explicitEmpty.fireworks, isNull);
      expect(explicitEmpty.background?.imageLightUrl, 'https://cdn.opencelst.cv/themes/light.webp');
      expect(explicitEmpty.background?.imageDarkUrl, isNull);
      expect(explicitEmpty.particles?.colors.length, 2);
      expect(explicitEmpty.particles?.speed, 1.2);
      final roundTrip = FeaturedThemeConfig.fromJson(explicitEmpty.toJson());
      expect(roundTrip?.hasExplicitEffects, isTrue);
      expect(roundTrip?.background?.urlForBrightness(false), 'https://cdn.opencelst.cv/themes/light.webp');
      expect(roundTrip?.background?.urlForBrightness(true), 'https://cdn.opencelst.cv/themes/light.webp');
      expect(roundTrip?.particles, explicitEmpty.particles);
    });

    test('ThemeController does not cache staleness on failure and retries on refresh', () async {
      SharedPreferences.setMockInitialValues({});
      var calls = 0;
      final client = MockClient((req) async {
        calls++;
        if (calls == 1) {
          return http.Response('err', 500);
        }
        return http.Response(
          jsonEncode({
            'ok': true,
            'theme': FeaturedThemeConfig.newYear2027.toJson(),
          }),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(client.close);

      final ctrl = ThemeController(httpClient: client);
      await ctrl.refreshFeaturedTheme('https://api.opencelst.cv');
      expect(calls, 1);
      expect(ctrl.featuredTheme, isNull);

      // Should retry immediately because the first fetch failed.
      await ctrl.refreshFeaturedThemeIfStale('https://api.opencelst.cv');
      expect(calls, 2);
      expect(ctrl.featuredTheme?.id, 'new_year_2027');

      // Multi-attempt startup retry recovers when attempt 1 fails.
      var retryCalls = 0;
      final retryClient = MockClient((req) async {
        retryCalls++;
        if (retryCalls == 1) {
          throw Exception('transient network error');
        }
        return http.Response(
          jsonEncode({
            'ok': true,
            'theme': FeaturedThemeConfig.newYear2027.toJson(),
          }),
          200,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(retryClient.close);

      final retryCtrl = ThemeController(httpClient: retryClient);
      await retryCtrl.refreshFeaturedTheme(
        'https://api.opencelst.cv',
        maxAttempts: 2,
        retryDelay: Duration.zero,
      );
      expect(retryCalls, 2);
      expect(retryCtrl.featuredTheme?.fireworks?.enabled, isTrue);
    });

    test('ExamHistoryStore archives and restores entries with source metadata', () async {
      SharedPreferences.setMockInitialValues({});
      final store = ExamHistoryStore();
      await store.bindUser('u-archive', syncRemote: false);
      await store.recordExam(ExamRecord(
        id: 'arch-1',
        section: ExamSection.full,
        paperId: 'custom-1',
        paperTitle: '自定义模拟卷',
        paperSourceType: 'custom_zip',
        paperSourceLabel: '自定义导入',
        candidateNo: '12345678',
        finishedAt: DateTime.now(),
        elapsedMs: 600000,
        partA: const PartAResult(score20: 16, accuracy: 85, fluency: 84, integrity: 90),
        partBQuestions: const [],
        partC: const OpenQuestionResult(
          label: 'Part C',
          prompt: 'p',
          transcript: 't',
          score: 18,
          fullScore: 24,
        ),
      ));
      expect(store.activeEntries.length, 1);
      expect(store.archivedEntries, isEmpty);
      expect(store.activeEntries.first.displaySourceLabel, '自定义导入');

      await store.setArchived('arch-1', true);
      expect(store.activeEntries, isEmpty);
      expect(store.archivedEntries.length, 1);
      expect(store.archivedEntries.first.archived, isTrue);

      await store.setArchived('arch-1', false);
      expect(store.activeEntries.length, 1);
      expect(store.archivedEntries, isEmpty);
    });

    test('InviteSummary.fromJson parses codes and invitedCount', () {
      final summary = InviteSummary.fromJson({
        'email_bound': true,
        'codes': [
          {'code': 'INV-AAAA-1111', 'used': false, 'created_at': 1760000000},
          {
            'code': 'INV-BBBB-2222',
            'used': true,
            'used_by': '10000002',
            'used_by_username': 'Bob',
            'used_at': 1760000100,
          },
        ],
      });
      expect(summary.emailBound, isTrue);
      expect(summary.codes.length, 2);
      expect(summary.invitedCount, 1);
      expect(summary.codes[1].usedByUsername, 'Bob');
    });

    test('AuthController handles revoked session 401 on verifySessionIfNeeded and exposes notice', () async {
      SharedPreferences.setMockInitialValues({});
      var returnRevoked = false;
      final client = MockClient((req) async {
        if (req.url.path == '/api/auth/login') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'token': 'tok-device-a',
              'user': {
                'user_id': '10008801',
                'username': 'Alice',
                'email': 'alice@example.com',
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/me' && returnRevoked) {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '账号密码已重置，当前设备的旧登录态已自动失效，请使用新密码重新登录',
              'code': 'session_revoked_password_reset',
              'session_invalidated': true,
            }),
            401,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('{"ok":false}', 404);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      await auth.login('Alice', 'password1');
      expect(auth.isAuthenticated, isTrue);
      expect(auth.activeToken, 'tok-device-a');
      final genBefore = auth.sessionGeneration;

      returnRevoked = true;
      final ok = await auth.verifySessionIfNeeded(minInterval: Duration.zero);
      expect(ok, isFalse);
      expect(auth.isAuthenticated, isFalse);
      expect(auth.activeToken, isNull);
      expect(auth.sessionGeneration, genBefore + 1);

      final notice = auth.consumePendingSessionInvalidNotice();
      expect(notice.code, 'session_revoked_password_reset');
      expect(notice.message, contains('账号密码已重置'));
      expect(auth.consumePendingSessionInvalidNotice().message, isNull);
    });

    test('AiPaperService.listUserJobs 401 invokes unauthorized handler and logs out AuthController', () async {
      SharedPreferences.setMockInitialValues({});
      final authClient = MockClient((req) async {
        if (req.url.path == '/api/auth/login') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'token': 'tok-old',
              'user': {'user_id': '10008802', 'username': 'Bob'},
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('{"ok":false}', 404);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: authClient,
      );
      addTearDown(auth.dispose);
      await auth.login('Bob', 'password1');
      expect(auth.isAuthenticated, isTrue);

      final aiClient = MockClient((req) async {
        if (req.url.path == '/api/generate-paper/jobs') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'error': '账号密码已重置，当前设备的旧登录态已自动失效，请使用新密码重新登录',
              'code': 'session_revoked_password_reset',
            }),
            401,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('unexpected', 500);
      });
      final svc = AiPaperService(XfKeyPool(), httpClient: aiClient);
      await svc.saveConfig(const AiPaperConfig(apiBaseUrl: 'https://api.opencelst.cv'));
      svc.setAuthTokenProvider(() => auth.activeToken);
      svc.setUnauthorizedHandler(auth.handleUnauthorizedResponse);

      final jobs = await svc.listUserJobs();
      await Future<void>.delayed(Duration.zero);
      expect(jobs, isNull);
      expect(auth.isAuthenticated, isFalse);
      expect(
        auth.consumePendingSessionInvalidNotice().code,
        'session_revoked_password_reset',
      );
    });

    test('AuthController.resetPassword while authenticated clears local session without /logout', () async {
      SharedPreferences.setMockInitialValues({});
      var logoutCalls = 0;
      final client = MockClient((req) async {
        if (req.url.path == '/api/auth/login') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'token': 'tok-active',
              'user': {
                'user_id': '10008803',
                'username': 'Carol',
                'email': 'carol@example.com',
              },
            }),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/password-reset') {
          return http.Response(
            jsonEncode({'ok': true, 'sessions_revoked': true}),
            200,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        if (req.url.path == '/api/auth/logout') {
          logoutCalls++;
          return http.Response(jsonEncode({'ok': true}), 200);
        }
        return http.Response('{"ok":false}', 404);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      await auth.login('Carol', 'oldpw123');
      expect(auth.isAuthenticated, isTrue);

      await auth.resetPassword(
        email: 'carol@example.com',
        code: '123456',
        newPassword: 'newpw456',
      );
      expect(auth.isAuthenticated, isFalse);
      expect(auth.activeToken, isNull);
      expect(logoutCalls, 0);
      expect(auth.consumePendingSessionInvalidNotice().message, isNull);
    });

    test('AuthController handles session_revoked_banned with appeal notice', () async {
      SharedPreferences.setMockInitialValues({
        'oc_native_session_token_v1': 'tok-banned',
        'oc_cached_user_account_v1': jsonEncode({
          'user_id': '10008899',
          'username': 'Dave',
          'email': 'dave@example.com',
        }),
      });
      final client = MockClient((req) async {
        if (req.url.path == '/api/auth/me') {
          return http.Response(
            jsonEncode({
              'ok': false,
              'code': 'session_revoked_banned',
              'error': '账号已被封禁，请联系 support@opencelst.cv 并附上 ID 10008899 申诉',
            }),
            401,
            headers: const {'content-type': 'application/json; charset=utf-8'},
          );
        }
        return http.Response('{"ok":false}', 404);
      });
      final auth = AuthController(
        apiBaseUrlProvider: () => 'https://api.opencelst.cv',
        client: client,
      );
      addTearDown(auth.dispose);

      await auth.initialize();
      expect(auth.isAuthenticated, isFalse);
      final notice = auth.consumePendingSessionInvalidNotice();
      expect(notice.code, 'session_revoked_banned');
      expect(notice.message, contains('support@opencelst.cv'));
    });

    test('AiGenerationProgress parses unified single-concurrency queue metrics', () {
      final p = AiGenerationProgress.fromJobJson({
        'job_id': 'j1',
        'section': 'part_a',
        'status': 'queued',
        'queued': true,
        'ahead_count': 3,
        'queue_position': 4,
        'queue_total': 5,
        'progress': 0,
        'message': '排队等待中，前方还有 3 人（整卷与专项共享队列）',
        'elapsed_sec': 12,
      });
      expect(p.queued, isTrue);
      expect(p.aheadCount, 3);
      expect(p.queuePosition, 4);
      expect(p.queueTotal, 5);
      expect(p.stageLabel, contains('前方 3 人'));
      final copied = p.copyWith(aheadCount: 1);
      expect(copied.queued, isTrue);
      expect(copied.aheadCount, 1);
    });

    test('sanitizeXfErrorText redacts authorization and signature parameters', () {
      final raw =
          'wss://ise-api.xfyun.cn/v2/open-ise?authorization=SECRET123&date=Tue&host=ise-api.xfyun.cn api_key=RAWKEY token=TOKVAL';
      final cleaned = sanitizeXfErrorText(raw);
      expect(cleaned, isNot(contains('SECRET123')));
      expect(cleaned, isNot(contains('RAWKEY')));
      expect(cleaned, isNot(contains('TOKVAL')));
    });

    test('EdgeTtsClient helpers generate deterministic silence MP3 and subtitles', () {
      final mp3 = EdgeTtsClient.buildSilence500msMp3();
      expect(mp3.length, greaterThan(100));
      final cues = EdgeTtsClient.buildSentenceSubtitles(
        'Hello world. Good morning.',
        const [],
        4000,
      );
      expect(cues, isNotEmpty);
    });

    test('PaperRepository.withProxyQuery and downloadOnlinePaper prefer proxy=1 on Web and fallback on native', () async {
      final exUri = Uri.parse('https://api.opencelst.cv/api/exercises/bank-001/download');
      expect(
        PaperRepository.withProxyQuery(exUri).toString(),
        'https://api.opencelst.cv/api/exercises/bank-001/download?proxy=1',
      );
      final bankUri = Uri.parse('https://api.opencelst.cv/api/papers/online-bank/download/full/bank-001.zip');
      expect(
        PaperRepository.withProxyQuery(bankUri).queryParameters['proxy'],
        '1',
      );
      final otherUri = Uri.parse('https://cdn.example.com/static/paper.zip');
      expect(PaperRepository.withProxyQuery(otherUri), otherUri);

      final samplePaper = CelstPaper.fromJson({
        'id': 'proxy-test-1',
        'title': 'Proxy Test Paper',
        'section': 'part_c',
        'partC': {
          'title': 'Part C',
          'storyHintZh': '提示',
          'keywords': const ['a'],
          'storyAudio': 'media/partC/story.mp3',
          'storyTranscript': 'Once upon a time there was a test story.',
          'sampleAnswer': 'This is a sample retelling.',
          'keyPoints': const ['k1'],
        },
      }, audioAssets: {
        'media/partC/story.mp3': Uint8List.fromList(const [1, 2, 3, 4]),
      });
      final zipBytes = PaperRepository.exportToZipBytes(samplePaper);
      final entry = const OnlinePaperEntry(
        id: 'bank-001',
        title: 'Proxy Test Paper',
        url: 'https://api.opencelst.cv/api/exercises/bank-001/download',
        category: 'online_bank',
      );
      final repo = PaperRepository();

      // Web uses ?proxy=1 first (no failed R2 CORS redirect)
      final webUrls = <String>[];
      final webClient = MockClient((req) async {
        webUrls.add(req.url.toString());
        return http.Response.bytes(
          zipBytes,
          200,
          headers: const {
            'content-type': 'application/zip',
            'content-disposition': 'attachment; filename="bank-001.zip"',
          },
        );
      });
      final loadedWeb = await repo.downloadOnlinePaperWithOptions(
        entry,
        client: webClient,
        isWebOverride: true,
      );
      expect(loadedWeb.id, 'proxy-test-1');
      expect(webUrls, ['https://api.opencelst.cv/api/exercises/bank-001/download?proxy=1']);

      // Native tries direct URL first and falls back to ?proxy=1 on failure
      final nativeUrls = <String>[];
      final nativeClient = MockClient((req) async {
        nativeUrls.add(req.url.toString());
        if (req.url.queryParameters['proxy'] == '1') {
          return http.Response.bytes(
            zipBytes,
            200,
            headers: const {
              'content-type': 'application/zip',
              'content-disposition': 'attachment; filename="bank-001.zip"',
            },
          );
        }
        return http.Response('transient failure', 502);
      });
      final loadedNative = await repo.downloadOnlinePaperWithOptions(
        entry,
        client: nativeClient,
        isWebOverride: false,
      );
      expect(loadedNative.id, 'proxy-test-1');
      expect(nativeUrls, [
        'https://api.opencelst.cv/api/exercises/bank-001/download',
        'https://api.opencelst.cv/api/exercises/bank-001/download?proxy=1',
      ]);
    });
  });
}
