import 'package:flutter_test/flutter_test.dart';
import 'package:opencelst/core/fonts/glyph_guard.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    GlyphGuard.resetForTesting();
  });

  tearDown(() {
    GlyphGuard.resetForTesting();
  });

  group('GlyphGuard under TestWidgetsFlutterBinding', () {
    test('initial state and graceful bitmap-absent behavior', () {
      expect(GlyphGuard.isExtLoaded, isFalse);
      // ASCII is always covered
      expect(GlyphGuard.isCodePointInCore(0x41), isTrue);
      // When _coverageBitmap is null, isCodePointInCore gracefully returns true even > 0xFFFF
      expect(GlyphGuard.isCodePointInCore(0x4E2D), isTrue);
      expect(GlyphGuard.isCodePointInCore(0x1F600), isTrue);

      expect(GlyphGuard.needsExtForText(''), isFalse);
      expect(GlyphGuard.needsExtForText('Hello 中文'), isFalse);
    });

    test('preloadCoreFonts, ensure and scheduleIdlePreload safely no-op', () async {
      await GlyphGuard.preloadCoreFonts();
      await GlyphGuard.ensure('测试文本 Test 123');
      GlyphGuard.scheduleIdlePreload();
      GlyphGuard.scheduleIdlePreload();
      expect(GlyphGuard.isExtLoaded, isFalse);
    });
  });
}
