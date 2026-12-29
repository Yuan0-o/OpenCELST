/// Pure-Dart streaming parser that splits an assistant reply into natural
/// multi-bubble messages (`[[split]]` markers or smart paragraph fallback).
library;

sealed class AssistantReplyEvent {
  const AssistantReplyEvent();
}

final class AssistantReplyText extends AssistantReplyEvent {
  final String text;
  const AssistantReplyText(this.text);
}

final class AssistantReplySplit extends AssistantReplyEvent {
  const AssistantReplySplit();
}

final RegExp _explicitSplitRe =
    RegExp(r'\[\[\s*split\s*\]\]', caseSensitive: false);
final RegExp _partialSplitSuffixRe =
    RegExp(r'\[\s*(?:\[\s*(?:s(?:p(?:l(?:i(?:t\s*(?:\]?)?)?)?)?)?)?)?$', caseSensitive: false);
final RegExp _headingLineRe =
    RegExp(r'^(?:#{1,6}\s+|[一二三四五六七八九十]+、|\d+[、.])');
final RegExp _majorSectionStartRe =
    RegExp(r'^(?:#{1,3}\s+|[二三四五六七八九十]+、)');
final RegExp _listItemStartRe =
    RegExp(r'^(?:[-*•]\s+|\d+[.)、]\s*|[①②③④⑤⑥⑦⑧⑨⑩])');

/// Incrementally turns raw SSE text deltas into bubble text & split events.
class AssistantReplyStreamParser {
  final int maxBubbles;
  final bool enableFallbackSplit;

  String _buffer = '';
  String _currentBubble = '';
  bool _pendingBreak = false;
  bool _explicitSplitSeen = false;
  bool _hasEmittedText = false;
  bool _trimLeadingOnNext = false;
  bool _inCodeFence = false;
  int _bubbleCount = 0;

  AssistantReplyStreamParser({
    this.maxBubbles = 5,
    this.enableFallbackSplit = true,
    bool initialHasEmittedText = false,
    int initialBubbleCount = 0,
  })  : _hasEmittedText = initialHasEmittedText,
        _bubbleCount = initialBubbleCount;

  List<AssistantReplyEvent> feed(String chunk) {
    if (chunk.isEmpty) return const [];
    _buffer += chunk.replaceAll('\r\n', '\n');
    return _drain(flushAll: false);
  }

  List<AssistantReplyEvent> flush() {
    return _drain(flushAll: true);
  }

  List<AssistantReplyEvent> _drain({required bool flushAll}) {
    final events = <AssistantReplyEvent>[];

    while (_buffer.isNotEmpty) {
      // 1) Explicit [[split]] delimiter takes priority.
      final splitMatch = _explicitSplitRe.firstMatch(_buffer);
      if (splitMatch != null) {
        final before = _buffer.substring(0, splitMatch.start);
        _emitText(before, events, trimRightBeforeBreak: true);
        _buffer = _buffer.substring(splitMatch.end);
        _explicitSplitSeen = true;
        if (_hasEmittedText) {
          if (_bubbleCount < maxBubbles) {
            _pendingBreak = true;
            _trimLeadingOnNext = true;
          } else {
            _emitText('\n\n', events);
          }
        }
        continue;
      }

      // 2) Smart paragraph fallback when model didn't emit explicit [[split]].
      if (enableFallbackSplit &&
          !_explicitSplitSeen &&
          _bubbleCount < (maxBubbles < 4 ? maxBubbles : 4) &&
          !_inCodeFence) {
        final paraIdx = _buffer.indexOf('\n\n');
        if (paraIdx >= 0) {
          final before = _buffer.substring(0, paraIdx);
          final candidateBefore = (_currentBubble + before).trimRight();
          final after = _buffer.substring(paraIdx + 2);
          final afterTrimmed = after.trimLeft();
          final nonWsCount = afterTrimmed.replaceAll(RegExp(r'\s+'), '').length;
          final fenceOpenAtPara =
              _inCodeFence ^ (_countCodeFences(before).isOdd);

          if (!fenceOpenAtPara && _canSplitBeforePara(candidateBefore)) {
            if (!flushAll && nonWsCount < 4) {
              // Wait for a few more characters to decide whether this is a list/continuation.
              _emitText(before, events);
              _buffer = _buffer.substring(paraIdx);
              break;
            }
            if (nonWsCount >= 4 && _canSplitAtNextPara(afterTrimmed)) {
              _emitText(before, events, trimRightBeforeBreak: true);
              _buffer = afterTrimmed;
              _pendingBreak = true;
              _trimLeadingOnNext = true;
              continue;
            }
          }

          // Not splitting here: emit through the blank line so we don't re-scan it.
          _emitText(_buffer.substring(0, paraIdx + 2), events);
          _buffer = after;
          continue;
        }
      }

      // 3) Hold back only a trailing partial prefix of [[split]] (never blocks [[goto:...]] or [0]).
      if (!flushAll) {
        final hold = _partialSplitHoldback(_buffer);
        if (hold > 0) {
          final safe = _buffer.substring(0, _buffer.length - hold);
          _emitText(safe, events);
          _buffer = _buffer.substring(_buffer.length - hold);
          break;
        }
        // Also hold a single trailing '\n' briefly so a split '\n' + '\n' across chunks is detected.
        if (enableFallbackSplit &&
            !_explicitSplitSeen &&
            !_inCodeFence &&
            _buffer.endsWith('\n')) {
          final safe = _buffer.substring(0, _buffer.length - 1);
          _emitText(safe, events);
          _buffer = '\n';
          break;
        }
      }

      _emitText(_buffer, events);
      _buffer = '';
    }

    return events;
  }

  int _countCodeFences(String text) {
    var count = 0;
    var idx = 0;
    while (true) {
      final f = text.indexOf('```', idx);
      if (f < 0) break;
      count += 1;
      idx = f + 3;
    }
    return count;
  }

  int _partialSplitHoldback(String s) {
    final m = _partialSplitSuffixRe.firstMatch(s);
    if (m == null) return 0;
    final matched = m.group(0) ?? '';
    return matched.isEmpty ? 0 : matched.length;
  }

  bool _canSplitBeforePara(String trimmedBefore) {
    if (trimmedBefore.length < 45) return false;
    final lastChar = trimmedBefore[trimmedBefore.length - 1];
    if (const {':', '：', ',', '，', '、', '(', '（'}.contains(lastChar)) {
      return false;
    }
    final lines = trimmedBefore.split('\n');
    String lastNonEmpty = '';
    for (var i = lines.length - 1; i >= 0; i--) {
      final line = lines[i].trim();
      if (line.isNotEmpty) {
        lastNonEmpty = line;
        break;
      }
    }
    if (lastNonEmpty.isEmpty || _headingLineRe.hasMatch(lastNonEmpty)) {
      return false;
    }
    return true;
  }

  bool _canSplitAtNextPara(String trimmedAfter) {
    if (trimmedAfter.isEmpty) return false;
    if (_majorSectionStartRe.hasMatch(trimmedAfter)) return true;
    if (_listItemStartRe.hasMatch(trimmedAfter)) return false;
    return true;
  }

  void _emitText(
    String raw,
    List<AssistantReplyEvent> events, {
    bool trimRightBeforeBreak = false,
  }) {
    var text = raw;
    if (trimRightBeforeBreak && !_hasEmittedText) {
      text = text.trimRight();
    }
    if (_trimLeadingOnNext) {
      text = text.trimLeft();
      if (text.isEmpty) return;
      _trimLeadingOnNext = false;
    }
    if (text.isEmpty) return;
    if (trimRightBeforeBreak) {
      text = text.trimRight();
      if (text.isEmpty) return;
    }

    // Track triple-backtick code fences across emitted text.
    var idx = 0;
    while (true) {
      final f = text.indexOf('```', idx);
      if (f < 0) break;
      _inCodeFence = !_inCodeFence;
      idx = f + 3;
    }

    if (!_hasEmittedText) {
      if (text.trim().isEmpty) return;
      text = text.trimLeft();
      _hasEmittedText = true;
      _bubbleCount = 1;
      _currentBubble = text;
      events.add(AssistantReplyText(text));
      return;
    }

    if (_pendingBreak) {
      if (text.trim().isEmpty) return;
      _pendingBreak = false;
      _bubbleCount += 1;
      _currentBubble = text;
      events.add(const AssistantReplySplit());
      events.add(AssistantReplyText(text));
      return;
    }

    _currentBubble += text;
    events.add(AssistantReplyText(text));
  }
}
