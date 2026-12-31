import 'dart:async';

import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import '../../ui/theme/desktop_perf.dart';
import '../auth/account_models.dart';
import '../models/celst_paper.dart';
import '../models/exam_result.dart';

/// Preloads Core and extended CJK glyphs (`NotoSansSC` + `NotoSansSymbols`)
/// before text enters the UI so characters never flash tofu (`.notdef`) boxes.
///
/// Works identically across Web, Android, iOS, Windows, MacOS, and Linux.
class GlyphGuard {
  static const String coreCoverageAsset = 'assets/fonts/core_coverage.bin';
  static const String coreRegularAsset = 'assets/fonts/NotoSansSC-Core-Regular.otf';
  static const String coreBoldAsset = 'assets/fonts/NotoSansSC-Core-Bold.otf';
  static const String coreSymbolsAsset = 'assets/fonts/NotoSansSymbols-Core.ttf';
  static const String extFontAsset = 'assets/fonts/NotoSansSC-Ext-Regular.otf';
  static const String familyName = 'NotoSansSC';
  static const String symbolsFamilyName = 'NotoSansSymbols';

  static Uint8List? _coverageBitmap;
  static Future<void>? _coverageFuture;
  static bool _coreLoaded = false;
  static Future<void>? _coreFuture;
  static bool _extLoaded = false;
  static Future<void>? _extFuture;
  static bool _idleScheduled = false;

  /// Visible for testing: resets cached coverage & ext load state.
  static void resetForTesting() {
    _coverageBitmap = null;
    _coverageFuture = null;
    _coreLoaded = false;
    _coreFuture = null;
    _extLoaded = false;
    _extFuture = null;
    _idleScheduled = false;
  }

  /// Visible for testing: returns whether the extended CJK font has been loaded.
  static bool get isExtLoaded => _extLoaded;

  /// Preloads Core CJK (Regular + Bold) and Symbols fonts plus coverage bitmap
  /// before the first frame renders so Chinese text paints cleanly with zero tofu flash.
  static Future<void> preloadCoreFonts() {
    if (_coreLoaded || _isFlutterTestBinding) return Future<void>.value();
    return _coreFuture ??= () async {
      try {
        await Future.wait([
          () async {
            final scLoader = FontLoader(familyName)
              ..addFont(rootBundle.load(coreRegularAsset))
              ..addFont(rootBundle.load(coreBoldAsset));
            await scLoader.load();
          }(),
          () async {
            final symLoader = FontLoader(symbolsFamilyName)
              ..addFont(rootBundle.load(coreSymbolsAsset));
            await symLoader.load();
          }(),
          _ensureCoverageLoaded(),
        ]);
        _coreLoaded = true;
      } catch (_) {
        // Keep startup resilient if font assets are absent in isolated tests.
        _coreFuture = null;
      }
    }();
  }

  /// Loads `assets/fonts/core_coverage.bin` once (8 KiB BMP bitset).
  static Future<void> _ensureCoverageLoaded() {
    if (_coverageBitmap != null) return Future<void>.value();
    return _coverageFuture ??= () async {
      try {
        final data = await rootBundle.load(coreCoverageAsset);
        final bytes = data.buffer.asUint8List(
          data.offsetInBytes,
          data.lengthInBytes,
        );
        if (bytes.length == 8192) {
          _coverageBitmap = bytes;
        }
      } catch (_) {
        // Gracefully degrade in minimal widget tests without bundled assets.
      }
    }();
  }

  /// Returns `true` when [codePoint] is covered by the preloaded Core fonts.
  static bool isCodePointInCore(int codePoint) {
    if (codePoint <= 0x7F) return true;
    final bitmap = _coverageBitmap;
    if (bitmap == null) return true;
    if (codePoint < 0 || codePoint > 0xFFFF) return false;
    final byteIdx = codePoint >> 3;
    final bitMask = 1 << (codePoint & 7);
    return (bitmap[byteIdx] & bitMask) != 0;
  }

  /// Returns `true` if any visible rune in [text] is outside the Core coverage bitmap.
  static bool needsExtForText(String text) {
    if (text.isEmpty || _extLoaded) return false;
    final bitmap = _coverageBitmap;
    if (bitmap == null) return false;
    for (final rune in text.runes) {
      if (rune <= 0x7F || rune == 0xFEFF) continue;
      if (rune > 0xFFFF) return true;
      final byteIdx = rune >> 3;
      final bitMask = 1 << (rune & 7);
      if ((bitmap[byteIdx] & bitMask) == 0) {
        return true;
      }
    }
    return false;
  }

  /// Loads `NotoSansSC-Ext-Regular.otf` into the `NotoSansSC` font family once.
  static Future<void> ensureExtLoaded() {
    if (_extLoaded) return Future<void>.value();
    return _extFuture ??= () async {
      try {
        final loader = FontLoader(familyName);
        loader.addFont(rootBundle.load(extFontAsset));
        await loader.load();
        _extLoaded = true;
      } catch (_) {
        // Keep app resilient if ext font is unavailable in isolated tests.
        _extFuture = null;
      }
    }();
  }

  /// Ensures all characters in [text] have ready glyphs before painting UI.
  static Future<void> ensure(String text) async {
    if (text.isEmpty || _extLoaded || _isFlutterTestBinding) return;
    await _ensureCoverageLoaded();
    if (needsExtForText(text)) {
      await ensureExtLoaded();
    }
  }

  /// Ensures all characters in [user] profile text have ready glyphs before painting UI.
  static Future<void> ensureUserAccount(UserAccount user) async {
    if (_extLoaded) return;
    await ensure('${user.username} ${user.email ?? ''} ${user.avatarInitial}');
  }

  /// Ensures all text fields of [paper] have ready glyphs before displaying it.
  static Future<void> ensurePaper(CelstPaper paper) async {
    if (_extLoaded) return;
    final buf = StringBuffer()
      ..writeln(paper.title)
      ..writeln(paper.description)
      ..writeln(paper.partA.title)
      ..writeln(paper.partA.text)
      ..writeln(paper.partB.title)
      ..writeln(paper.partB.scenarioZh)
      ..writeln(paper.partB.dialogueTranscript)
      ..writeln(paper.partC.title)
      ..writeln(paper.partC.storyHintZh)
      ..writeln(paper.partC.storyTranscript)
      ..writeln(paper.partC.sampleAnswer);
    for (final v in paper.partB.vocabHints) {
      buf.writeln(v);
    }
    for (final q in paper.partB.threeQuestions) {
      buf
        ..writeln(q.promptZh)
        ..writeln(q.computerReplyTranscript);
    }
    for (final a in paper.partB.fiveAnswers) {
      buf.writeln(a.questionEn);
    }
    for (final kw in paper.partC.keywords) {
      buf
        ..writeln(kw.en)
        ..writeln(kw.zh);
    }
    await ensure(buf.toString());
  }

  /// Ensures all text fields in an [ExamRecord] have ready glyphs before rendering scores.
  static Future<void> ensureExamRecord(ExamRecord record) async {
    if (_extLoaded) return;
    final buf = StringBuffer()
      ..writeln(record.paperTitle)
      ..writeln(record.partA.statusNote)
      ..writeln(record.partC.prompt)
      ..writeln(record.partC.transcript)
      ..writeln(record.partC.feedback)
      ..writeln(record.partC.referenceAnswer);
    for (final w in record.partA.words) {
      buf
        ..writeln(w.word)
        ..writeln(w.ipaHint)
        ..writeln(w.phonemeNote);
    }
    for (final q in record.partBQuestions) {
      buf
        ..writeln(q.label)
        ..writeln(q.prompt)
        ..writeln(q.transcript)
        ..writeln(q.feedback)
        ..writeln(q.referenceAnswer);
    }
    await ensure(buf.toString());
  }

  static bool get _isFlutterTestBinding {
    try {
      final name = WidgetsBinding.instance.runtimeType.toString();
      return name.contains('TestWidgetsFlutterBinding');
    } catch (_) {
      return false;
    }
  }

  /// Schedules a low-priority idle prefetch of the extended CJK font after first frame.
  /// Skipped automatically under `TestWidgetsFlutterBinding` to prevent asynchronous
  /// `fontsChange` system callbacks from firing after widget test teardown.
  static void scheduleIdlePreload() {
    if (_idleScheduled || _extLoaded || _isFlutterTestBinding) return;
    // Windows: registering the 9 MB extended CJK face re-lays out all text and
    // stalls input; it is still loaded on demand by [ensure].
    if (isLowEffectsDesktop) return;
    _idleScheduled = true;
    try {
      SchedulerBinding.instance.addPostFrameCallback((_) {
        SchedulerBinding.instance.scheduleTask(
          () {
            unawaited(_ensureCoverageLoaded().then((_) => ensureExtLoaded()));
          },
          Priority.idle,
        );
      });
    } catch (_) {
      // Ignore if called outside a bound Flutter scheduler.
    }
  }
}
