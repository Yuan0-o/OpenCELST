import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/ai/ai_provider_channel.dart';
import '../../core/ai/assistant_service.dart';
import '../../core/ai/assistant_store.dart';
import '../../core/ai/base_model_settings.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/history/exam_history_store.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../widgets/floating_glass_nav_bar.dart';
import '../widgets/tab_hero_card.dart';
import 'in_app_browser_screen.dart';

/// "AI 助手" tab: a chat-app style conversation with streaming output,
/// auto-follow (interrupted by user scroll), multiple conversations and an
/// advanced settings sheet for a custom OpenAI-compatible endpoint.
class AssistantTabView extends StatefulWidget {
  static const Key composerKey = Key('assistant-composer');
  static const Key sendButtonKey = Key('assistant-send');
  static const Key stopButtonKey = Key('assistant-stop');
  static const Key newChatKey = Key('assistant-new-chat');
  static const Key historyButtonKey = Key('assistant-history');
  static const Key settingsButtonKey = Key('assistant-settings');
  static const Key jumpToBottomKey = Key('assistant-jump-bottom');

  final AuthController? authController;
  final ExamHistoryStore? historyStore;

  /// Called for `[[goto:home|training|history|account]]` replies.
  final ValueChanged<String>? onNavigate;
  final AssistantService? service;

  const AssistantTabView({
    super.key,
    this.authController,
    this.historyStore,
    this.onNavigate,
    this.service,
  });

  @override
  State<AssistantTabView> createState() => _AssistantTabViewState();
}

class _AssistantTabViewState extends State<AssistantTabView> {
  static const List<String> _quickPrompts = [
    '帮我分析最近的成绩',
    '给我制定今天的练习计划',
    'Part B 怎么快速提分？',
    '推荐一些听说备考资料',
  ];

  final AssistantStore _store = AssistantStore();
  final TextEditingController _input = TextEditingController();
  final FocusNode _inputFocus = FocusNode();
  final ScrollController _scroll = ScrollController();
  final ValueNotifier<bool> _showJump = ValueNotifier<bool>(false);

  AssistantService? _service;
  AssistantCustomLlm _custom = const AssistantCustomLlm();
  BaseModelSettings _baseModels = const BaseModelSettings();
  AssistantConversation? _current;
  String? _boundUserId;

  bool _streaming = false;
  bool _follow = true;
  bool _reduceMotion = false;
  StreamSubscription<String>? _sub;
  Timer? _revealTimer;
  String _pending = '';
  bool _streamDone = false;
  String? _streamError;

  AuthController? get _auth => widget.authController;

  bool get _isTouchPlatform =>
      !kIsWeb &&
      (defaultTargetPlatform == TargetPlatform.android ||
          defaultTargetPlatform == TargetPlatform.iOS);

  @override
  void initState() {
    super.initState();
    _auth?.addListener(_onAuthChanged);
    widget.historyStore?.addListener(_onHistoryChanged);
    AssistantCustomLlm.changes.addListener(_onCustomLlmChanged);
    BaseModelSettings.changes.addListener(_onBaseModelsChanged);
    unawaited(_loadCustom());
    unawaited(_loadBaseModels());
    _onAuthChanged();
  }

  @override
  void didUpdateWidget(covariant AssistantTabView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.authController != widget.authController) {
      oldWidget.authController?.removeListener(_onAuthChanged);
      widget.authController?.addListener(_onAuthChanged);
      _service = null;
      _onAuthChanged();
    }
    if (oldWidget.historyStore != widget.historyStore) {
      oldWidget.historyStore?.removeListener(_onHistoryChanged);
      widget.historyStore?.addListener(_onHistoryChanged);
    }
  }

  @override
  void dispose() {
    AssistantCustomLlm.changes.removeListener(_onCustomLlmChanged);
    BaseModelSettings.changes.removeListener(_onBaseModelsChanged);
    _auth?.removeListener(_onAuthChanged);
    widget.historyStore?.removeListener(_onHistoryChanged);
    _sub?.cancel();
    _revealTimer?.cancel();
    _input.dispose();
    _inputFocus.dispose();
    _scroll.dispose();
    _showJump.dispose();
    _store.dispose();
    super.dispose();
  }

  AssistantService? get _svc {
    final a = _auth;
    if (a == null) return null;
    return _service ??= widget.service ?? AssistantService(a);
  }

  void _onCustomLlmChanged() {
    unawaited(_loadCustom());
  }

  void _onBaseModelsChanged() {
    unawaited(_loadBaseModels());
  }

  Future<void> _loadCustom() async {
    final c = await AssistantCustomLlm.load();
    if (!mounted) return;
    setState(() => _custom = c);
  }

  Future<void> _loadBaseModels() async {
    final m = await BaseModelSettings.load();
    if (!mounted) return;
    setState(() => _baseModels = m);
  }

  void _onAuthChanged() {
    final uid = _auth?.user?.userId;
    if (uid == null || uid.isEmpty) {
      if (_boundUserId != null) {
        _stopSilently();
        setState(() {
          _boundUserId = null;
          _current = null;
        });
      }
      return;
    }
    if (uid == _boundUserId) return;
    _boundUserId = uid;
    unawaited(_initForUser(uid));
  }

  Future<void> _initForUser(String uid) async {
    await _store.bindUser(uid);
    if (!mounted || _boundUserId != uid) return;
    AssistantConversation? resume;
    if (_store.conversations.isNotEmpty) {
      final c = _store.conversations.first;
      if (DateTime.now().difference(c.updatedAt) < const Duration(hours: 6)) {
        resume = c;
      }
    }
    setState(() => _current = resume ?? _newConversation());
    _scheduleScroll(force: true);
  }

  void _onHistoryChanged() {
    final c = _current;
    if (c == null || _streaming || c.hasUserMessage || !mounted) return;
    if (c.messages.isNotEmpty && c.messages.first.isGreeting) {
      setState(() => c.messages[0] = _makeGreeting());
    }
  }

  AssistantMessage _makeGreeting() {
    final now = DateTime.now();
    final store = widget.historyStore;
    ExamHistoryEntry? latest;
    HistorySummaryStats? stats;
    if (store != null) {
      stats = store.summary;
      final list = [...store.activeEntries]
        ..sort((a, b) => b.createdAt.compareTo(a.createdAt));
      if (list.isNotEmpty) latest = list.first;
    }
    final text = buildAssistantGreeting(
      name: _auth?.user?.username ?? '',
      now: now,
      stats: stats,
      latest: latest,
    );
    unawaited(GlyphGuard.ensure(text));
    return AssistantMessage(
      id: 'greeting',
      role: 'assistant',
      content: text,
      createdAt: now,
      isGreeting: true,
    );
  }

  AssistantConversation _newConversation() {
    final c = _store.create();
    c.messages.add(_makeGreeting());
    return c;
  }

  // ---------------------------------------------------------------- sending

  Future<void> _send(String raw) async {
    final text = raw.trim();
    final conv = _current;
    if (text.isEmpty || _streaming || conv == null || _svc == null) return;
    _input.clear();
    final now = DateTime.now();
    setState(() {
      conv.messages.add(AssistantMessage(
        id: 'u${now.microsecondsSinceEpoch}',
        role: 'user',
        content: text,
        createdAt: now,
      ));
      conv.messages.add(AssistantMessage(
        id: 'a${now.microsecondsSinceEpoch}',
        role: 'assistant',
        content: '',
        createdAt: now,
      ));
      _streaming = true;
      _follow = true;
    });
    unawaited(GlyphGuard.ensure(text));
    unawaited(_store.save(conv));
    _scheduleScroll(force: true);
    _runStream(conv);
  }

  void _runStream(AssistantConversation conv) {
    final svc = _svc;
    if (svc == null) return;
    _pending = '';
    _streamDone = false;
    _streamError = null;
    final history = conv.messages.sublist(0, conv.messages.length - 1);
    final ctx = buildAssistantContext(
      user: _auth?.user,
      history: widget.historyStore,
    );
    _sub?.cancel();
    _sub = svc
        .streamChat(
          history: history,
          context: ctx,
          custom: _custom,
          modelId: _baseModels.assistantModelId,
        )
        .listen(
      (d) {
        _pending += d;
        unawaited(GlyphGuard.ensure(d));
        _startReveal();
      },
      onError: (Object e) {
        _streamError = e is AssistantException ? e.message : '网络异常，请重试';
        _streamDone = true;
        if (_pending.isEmpty && _streaming) {
          _finish();
        } else {
          _startReveal();
        }
      },
      onDone: () {
        _streamDone = true;
        if (_pending.isEmpty && _streaming) {
          _finish();
        } else {
          _startReveal();
        }
      },
      cancelOnError: true,
    );
  }

  void _startReveal() {
    _revealTimer ??=
        Timer.periodic(const Duration(milliseconds: 30), (_) => _tick());
  }

  void _tick() {
    final conv = _current;
    if (!mounted || conv == null || !_streaming) {
      _revealTimer?.cancel();
      _revealTimer = null;
      return;
    }
    if (_pending.isEmpty) {
      if (_streamDone) _finish();
      return;
    }
    var n = _reduceMotion
        ? _pending.length
        : math.max(1, (_pending.length / 10).ceil());
    n = math.min(n, _pending.length);
    if (n < _pending.length) {
      final unit = _pending.codeUnitAt(n - 1);
      if (unit >= 0xD800 && unit <= 0xDBFF) n++;
    }
    final piece = _pending.substring(0, n);
    _pending = _pending.substring(n);
    setState(() {
      final last = conv.messages.last;
      conv.messages[conv.messages.length - 1] =
          last.copyWith(content: last.content + piece);
    });
    _scheduleScroll();
    if (_pending.isEmpty && _streamDone) {
      _finish();
    }
  }

  void _finish() {
    _revealTimer?.cancel();
    _revealTimer = null;
    final conv = _current;
    if (conv == null) return;
    final err = _streamError;
    String? action;
    setState(() {
      _streaming = false;
      final last = conv.messages.last;
      if (err != null) {
        if (last.content.trim().isEmpty) {
          conv.messages[conv.messages.length - 1] =
              last.copyWith(content: err, isError: true);
        } else {
          conv.messages[conv.messages.length - 1] =
              last.copyWith(content: '${last.content}\n\n（已中断：$err）');
        }
      } else if (last.content.trim().isEmpty) {
        conv.messages[conv.messages.length - 1] =
            last.copyWith(content: '我这边暂时没想好怎么回答，换个说法再问问我吧。', isError: true);
      } else {
        action = last.content;
      }
    });
    unawaited(GlyphGuard.ensure(conv.messages.last.content).then((_) {
      if (mounted) setState(() {});
    }));
    unawaited(_store.save(conv));
    if (action != null) _runActions(action!);
  }

  void _runActions(String full) {
    final actions = parseAssistantActions(full);
    if (actions.isEmpty || !mounted) return;
    final a = actions.first;
    if (a.kind == 'open') {
      final uri = Uri.tryParse(a.value);
      if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return;
      Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => InAppBrowserScreen(initialUrl: a.value),
        ),
      );
    } else if (a.kind == 'goto') {
      widget.onNavigate?.call(a.value);
    }
  }

  /// User tapped stop: keep what has been revealed (plus buffered text).
  void _stop() {
    final conv = _current;
    if (!_streaming || conv == null) return;
    _sub?.cancel();
    _sub = null;
    final rest = _pending;
    _pending = '';
    _streamError = null;
    _revealTimer?.cancel();
    _revealTimer = null;
    setState(() {
      _streaming = false;
      final last = conv.messages.last;
      final content = last.content + rest;
      if (content.trim().isEmpty) {
        conv.messages.removeLast();
        if (conv.messages.isNotEmpty && conv.messages.last.isUser) {
          // Put the question back so the user can edit & resend.
          _input.text = conv.messages.last.content;
          conv.messages.removeLast();
        }
      } else {
        conv.messages[conv.messages.length - 1] =
            last.copyWith(content: content);
      }
    });
    unawaited(_store.save(conv));
  }

  void _stopSilently() {
    _sub?.cancel();
    _sub = null;
    _revealTimer?.cancel();
    _revealTimer = null;
    _pending = '';
    _streaming = false;
  }

  void _retry() {
    final conv = _current;
    if (conv == null || _streaming || _svc == null) return;
    if (conv.messages.isEmpty || !conv.messages.last.isError) return;
    final now = DateTime.now();
    setState(() {
      conv.messages.removeLast();
      conv.messages.add(AssistantMessage(
        id: 'a${now.microsecondsSinceEpoch}',
        role: 'assistant',
        content: '',
        createdAt: now,
      ));
      _streaming = true;
      _follow = true;
    });
    _scheduleScroll(force: true);
    _runStream(conv);
  }

  void _newChat() {
    final cur = _current;
    if (cur != null && !cur.hasUserMessage && !_streaming) {
      // Already a fresh conversation – just refresh the greeting.
      setState(() => cur.messages[0] = _makeGreeting());
      return;
    }
    _stopSilently();
    if (cur != null) unawaited(_store.save(cur));
    setState(() {
      _current = _newConversation();
      _follow = true;
    });
    _scheduleScroll(force: true);
  }

  void _openConversation(AssistantConversation c) {
    if (c.id == _current?.id) return;
    final cur = _current;
    _stopSilently();
    if (cur != null && cur.hasUserMessage) unawaited(_store.save(cur));
    setState(() {
      _current = c;
      _follow = true;
    });
    _scheduleScroll(force: true);
  }

  // ----------------------------------------------------------------- scroll

  void _scheduleScroll({bool force = false}) {
    if (!force && !_follow) return;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      if (!force && !_follow) return;
      final max = _scroll.position.maxScrollExtent;
      if ((_scroll.offset - max).abs() > 0.5) _scroll.jumpTo(max);
    });
  }

  bool _onScrollNotification(ScrollNotification n) {
    if (n.depth != 0) return false;
    final m = n.metrics;
    _showJump.value = m.extentAfter > 120;
    if (n is ScrollStartNotification && n.dragDetails != null) {
      // Touching / dragging the list interrupts auto-follow while streaming.
      if (_streaming) _follow = false;
    } else if (n is ScrollUpdateNotification) {
      final up = n.dragDetails != null && (n.scrollDelta ?? 0) < 0;
      if (up) {
        _follow = false;
      } else if (!_follow && m.extentAfter < 24) {
        _follow = true;
      }
    } else if (n is ScrollEndNotification && m.extentAfter < 48) {
      _follow = true;
    }
    return false;
  }

  void _onPointerSignal(PointerSignalEvent e) {
    if (e is PointerScrollEvent && e.scrollDelta.dy < 0 && _streaming) {
      _follow = false;
    }
  }

  void _jumpToBottom() {
    _follow = true;
    if (!_scroll.hasClients) return;
    final max = _scroll.position.maxScrollExtent;
    if (_reduceMotion) {
      _scroll.jumpTo(max);
    } else {
      _scroll.animateTo(
        max,
        duration: const Duration(milliseconds: 260),
        curve: Curves.easeOutCubic,
      );
    }
  }

  // ------------------------------------------------------------------ build

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    _reduceMotion = MediaQuery.disableAnimationsOf(context);
    final conv = _current;
    if (_auth?.user == null || conv == null) {
      return _buildLocked(context, p);
    }
    final topPad = MediaQuery.paddingOf(context).top;
    return Column(
      children: [
        _buildHeader(context, p, topPad),
        Expanded(
          child: Stack(
            children: [
              Positioned.fill(child: _buildMessages(context, p, conv)),
              Positioned(
                right: 16,
                bottom: 8,
                child: ValueListenableBuilder<bool>(
                  valueListenable: _showJump,
                  builder: (_, show, __) => show
                      ? _CircleIconButton(
                          key: AssistantTabView.jumpToBottomKey,
                          icon: Icons.arrow_downward_rounded,
                          tooltip: '回到底部',
                          background: p.surface,
                          foreground: p.accent,
                          border: p.border,
                          onTap: _jumpToBottom,
                        )
                      : const SizedBox.shrink(),
                ),
              ),
            ],
          ),
        ),
        _buildComposer(context, p),
      ],
    );
  }

  Widget _buildLocked(BuildContext context, CelstPalette p) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(IosSpacing.s32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            _AssistantAvatar(size: 64, palette: p),
            const SizedBox(height: IosSpacing.s16),
            Text('登录后即可使用 AI 助手',
                style: IosText.title3(color: p.label)),
            const SizedBox(height: IosSpacing.s8),
            Text(
              '小柯会结合你的历史成绩，给出个性化的学习建议',
              textAlign: TextAlign.center,
              style: IosText.subheadline(color: p.secondaryLabel),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildHeader(BuildContext context, CelstPalette p, double topPad) {
    final custom = _custom.isActive;
    return Container(
      padding: EdgeInsets.fromLTRB(16, topPad + 8, 8, 8),
      decoration: BoxDecoration(
        color: p.canvasBg.withValues(alpha: 0.94),
        border: Border(bottom: BorderSide(color: p.separator, width: 0.5)),
      ),
      child: Center(
        child: ConstrainedBox(
          constraints:
              BoxConstraints(maxWidth: celstTabMaxWidth(context) + 32),
          child: Row(
            children: [
              _AssistantAvatar(size: 40, palette: p),
              const SizedBox(width: IosSpacing.s12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text('AI 助手',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: p.label)),
                    Text(
                      custom ? '小柯 · 自定义模型' : '小柯 · 懂你的学习伙伴',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.caption1(color: p.secondaryLabel),
                    ),
                  ],
                ),
              ),
              _HeaderAction(
                key: AssistantTabView.historyButtonKey,
                icon: Icons.forum_outlined,
                tooltip: '历史对话',
                color: p.accent,
                onTap: _showConversations,
              ),
              _HeaderAction(
                key: AssistantTabView.newChatKey,
                icon: Icons.add_comment_outlined,
                tooltip: '新对话',
                color: p.accent,
                onTap: _newChat,
              ),
              _HeaderAction(
                key: AssistantTabView.settingsButtonKey,
                icon: Icons.tune_rounded,
                tooltip: '高级设置',
                color: p.accent,
                onTap: _showSettings,
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildMessages(
      BuildContext context, CelstPalette p, AssistantConversation conv) {
    final msgs = conv.messages;
    final maxW = celstTabMaxWidth(context);
    return Listener(
      onPointerSignal: _onPointerSignal,
      child: NotificationListener<ScrollNotification>(
        onNotification: _onScrollNotification,
        child: ListView.builder(
          controller: _scroll,
          physics: const AlwaysScrollableScrollPhysics(
            parent: BouncingScrollPhysics(),
          ),
          keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 12),
          itemCount: msgs.length,
          itemBuilder: (ctx, i) {
            final m = msgs[i];
            final isLast = i == msgs.length - 1;
            final streamingThis = _streaming && isLast && !m.isUser;
            return Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: maxW),
                child: Padding(
                  padding: const EdgeInsets.only(bottom: 14),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      _MessageBubble(
                        key: ValueKey<String>('assistant-msg-${m.id}'),
                        message: m,
                        palette: p,
                        streaming: streamingThis,
                        reduceMotion: _reduceMotion,
                        maxBubbleWidth: maxW * 0.86,
                        onRetry: (m.isError && isLast && !_streaming)
                            ? _retry
                            : null,
                      ),
                      if (m.isGreeting && !conv.hasUserMessage) ...[
                        const SizedBox(height: IosSpacing.s12),
                        Padding(
                          padding: const EdgeInsets.only(left: 40),
                          child: Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              for (final q in _quickPrompts)
                                _QuickChip(
                                  label: q,
                                  palette: p,
                                  onTap: () => _send(q),
                                ),
                            ],
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _buildComposer(BuildContext context, CelstPalette p) {
    final bottom = floatingNavBottomClearance(context);
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 4, 16, bottom),
      child: Center(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Container(
            key: AssistantTabView.composerKey,
            decoration: BoxDecoration(
              color: p.surface,
              borderRadius: BorderRadius.circular(IosRadius.lg),
              border: Border.all(color: p.border, width: 0.8),
            ),
            padding: const EdgeInsets.fromLTRB(4, 4, 6, 4),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: Focus(
                    onKeyEvent: _onKey,
                    child: TextField(
                      controller: _input,
                      focusNode: _inputFocus,
                      minLines: 1,
                      maxLines: 5,
                      textInputAction: TextInputAction.newline,
                      keyboardType: TextInputType.multiline,
                      cursorColor: p.accent,
                      style: IosText.body(color: p.label),
                      decoration: InputDecoration(
                        isCollapsed: true,
                        border: InputBorder.none,
                        enabledBorder: InputBorder.none,
                        focusedBorder: InputBorder.none,
                        filled: false,
                        hintText: '问问小柯…',
                        hintStyle: IosText.body(color: p.tertiaryLabel),
                        contentPadding: const EdgeInsets.symmetric(
                          horizontal: 14,
                          vertical: 12,
                        ),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 4),
                Padding(
                  padding: const EdgeInsets.only(bottom: 0),
                  child: ValueListenableBuilder<TextEditingValue>(
                    valueListenable: _input,
                    builder: (_, v, __) {
                      final can = v.text.trim().isNotEmpty;
                      if (_streaming) {
                        return _SendButton(
                          key: AssistantTabView.stopButtonKey,
                          icon: Icons.stop_rounded,
                          tooltip: '停止生成',
                          fill: p.label,
                          onTap: _stop,
                        );
                      }
                      return _SendButton(
                        key: AssistantTabView.sendButtonKey,
                        icon: Icons.arrow_upward_rounded,
                        tooltip: '发送',
                        fill: can ? p.accent : p.tertiaryFill,
                        onTap: can ? () => _send(_input.text) : null,
                      );
                    },
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  KeyEventResult _onKey(FocusNode node, KeyEvent e) {
    if (e is! KeyDownEvent || _isTouchPlatform) return KeyEventResult.ignored;
    if (e.logicalKey != LogicalKeyboardKey.enter &&
        e.logicalKey != LogicalKeyboardKey.numpadEnter) {
      return KeyEventResult.ignored;
    }
    if (HardwareKeyboard.instance.isShiftPressed) return KeyEventResult.ignored;
    final comp = _input.value.composing;
    if (comp.isValid && !comp.isCollapsed) return KeyEventResult.ignored;
    unawaited(_send(_input.text));
    return KeyEventResult.handled;
  }

  // ----------------------------------------------------------------- sheets

  String _fmtTime(DateTime d) {
    String two(int v) => v.toString().padLeft(2, '0');
    return '${d.month}/${d.day} ${two(d.hour)}:${two(d.minute)}';
  }

  void _showConversations() {
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setSheet) {
            final list = _store.conversations;
            return ConstrainedBox(
              constraints: BoxConstraints(
                maxHeight: MediaQuery.sizeOf(ctx).height * 0.6,
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(20, 4, 8, 4),
                    child: Row(
                      children: [
                        Expanded(
                          child: Text('历史对话',
                              style: IosText.title3(color: p.label)),
                        ),
                        if (list.isNotEmpty)
                          TextButton(
                            onPressed: () async {
                              await _store.clearAll();
                              if (ctx.mounted) setSheet(() {});
                              if (mounted) _newChat();
                            },
                            child: Text('清空',
                                style: IosText.body(color: p.redText)),
                          ),
                      ],
                    ),
                  ),
                  if (list.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 40),
                      child: Center(
                        child: Text('还没有历史对话',
                            style:
                                IosText.subheadline(color: p.secondaryLabel)),
                      ),
                    )
                  else
                    Flexible(
                      child: ListView.separated(
                        shrinkWrap: true,
                        padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
                        itemCount: list.length,
                        separatorBuilder: (_, __) => Divider(
                            height: 0.5, thickness: 0.5, color: p.separator),
                        itemBuilder: (_, i) {
                          final c = list[i];
                          final active = c.id == _current?.id;
                          return GestureDetector(
                            behavior: HitTestBehavior.opaque,
                            onTap: () {
                              Navigator.of(ctx).pop();
                              _openConversation(c);
                            },
                            child: ConstrainedBox(
                              constraints:
                                  const BoxConstraints(minHeight: 56),
                              child: Row(
                                children: [
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Text(
                                          c.title,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: IosText.body(
                                              color: active
                                                  ? p.accent
                                                  : p.label),
                                        ),
                                        const SizedBox(height: 2),
                                        Text(
                                          _fmtTime(c.updatedAt),
                                          style: IosText.caption1(
                                              color: p.secondaryLabel),
                                        ),
                                      ],
                                    ),
                                  ),
                                  _HeaderAction(
                                    icon: Icons.delete_outline_rounded,
                                    tooltip: '删除',
                                    color: p.redText,
                                    onTap: () async {
                                      final wasCurrent = c.id == _current?.id;
                                      await _store.delete(c.id);
                                      if (ctx.mounted) setSheet(() {});
                                      if (wasCurrent && mounted) {
                                        _stopSilently();
                                        setState(
                                            () => _current = _newConversation());
                                      }
                                    },
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  void _showSettings() {
    final url = TextEditingController(text: _custom.baseUrl);
    final key = TextEditingController(text: _custom.apiKey);
    final model = TextEditingController(text: _custom.model);
    var selectedAssistantModel = _baseModels.assistantModelId;
    final assistantModels =
        BaseModelCatalog.forCapability(AiCapability.assistant);
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        InputDecoration deco(String label, String hint) => InputDecoration(
              labelText: label,
              hintText: hint,
              filled: true,
              fillColor: p.tertiaryFill,
              labelStyle: IosText.subheadline(color: p.secondaryLabel),
              hintStyle: IosText.body(color: p.tertiaryLabel),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(IosRadius.sm),
                borderSide: BorderSide.none,
              ),
              enabledBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(IosRadius.sm),
                borderSide: BorderSide.none,
              ),
              focusedBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(IosRadius.sm),
                borderSide: BorderSide(color: p.accent, width: 1),
              ),
            );
        return Flexible(
          child: StatefulBuilder(
            builder: (sheetCtx, setSheet) => Padding(
              padding: EdgeInsets.only(
                bottom: MediaQuery.viewInsetsOf(sheetCtx).bottom,
              ),
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text('高级设置', style: IosText.title3(color: p.label)),
                    const SizedBox(height: IosSpacing.s12),
                    CelstGroupedList(
                      header: '助手底层模型 · 单选',
                      children: [
                        for (final m in assistantModels)
                          CelstGroupedRow(
                            icon: m.id == BaseModelCatalog.sparkLiteId
                                ? Icons.bolt_rounded
                                : Icons.auto_awesome_rounded,
                            iconBg: m.id == BaseModelCatalog.sparkLiteId
                                ? p.orange
                                : p.indigo,
                            title: m.name,
                            subtitle: m.subtitle,
                            trailing: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                if (m.badge != null) ...[
                                  CelstPillBadge(
                                    label: m.badge!,
                                    color: m.isUnverified
                                        ? p.orangeText
                                        : p.accent,
                                    backgroundColor: m.isUnverified
                                        ? p.orangeBg
                                        : p.accentSoft,
                                  ),
                                  const SizedBox(width: IosSpacing.s8),
                                ],
                                Icon(
                                  selectedAssistantModel == m.id
                                      ? Icons.check_circle_rounded
                                      : Icons.radio_button_unchecked_rounded,
                                  size: 22,
                                  color: selectedAssistantModel == m.id
                                      ? p.accent
                                      : p.tertiaryLabel,
                                ),
                              ],
                            ),
                            onTap: () {
                              triggerIosHaptic(selection: true);
                              setSheet(() => selectedAssistantModel = m.id);
                            },
                          ),
                      ],
                    ),
                    const SizedBox(height: IosSpacing.s16),
                    Text(
                      '也可以接入自己的大模型：接口需兼容 OpenAI Chat Completions '
                      '规范（POST {接口地址}/chat/completions，支持流式 SSE，'
                      '必须为 https 地址）。内置提示词与默认模型完全一致，仅替换模型。'
                      '留空接口地址即使用上方选中的底层模型。',
                      style: IosText.footnote(color: p.secondaryLabel),
                    ),
                    const SizedBox(height: IosSpacing.s12),
                    TextField(
                      controller: url,
                      keyboardType: TextInputType.url,
                      autocorrect: false,
                      style: IosText.body(color: p.label),
                      decoration: deco('接口地址', 'https://api.example.com/v1'),
                    ),
                    const SizedBox(height: IosSpacing.s12),
                    TextField(
                      controller: key,
                      obscureText: true,
                      autocorrect: false,
                      enableSuggestions: false,
                      style: IosText.body(color: p.label),
                      decoration: deco('API Key', 'sk-…'),
                    ),
                    const SizedBox(height: IosSpacing.s12),
                    TextField(
                      controller: model,
                      autocorrect: false,
                      style: IosText.body(color: p.label),
                      decoration: deco('模型名称', '例如 deepseek-chat'),
                    ),
                    const SizedBox(height: IosSpacing.s20),
                    Row(
                      children: [
                        Expanded(
                          child: GlassButton(
                            variant: GlassButtonVariant.glass,
                            onPressed: () async {
                              const c = AssistantCustomLlm();
                              final nextModels =
                                  _baseModels.selectAssistantModel(
                                BaseModelCatalog.sparkId,
                              );
                              await c.save();
                              await nextModels.save();
                              if (!mounted) return;
                              setState(() {
                                _custom = c;
                                _baseModels = nextModels;
                              });
                              if (ctx.mounted) Navigator.of(ctx).pop();
                            },
                            child: const Text('恢复默认'),
                          ),
                        ),
                        const SizedBox(width: IosSpacing.s12),
                        Expanded(
                          child: GlassButton(
                            onPressed: () async {
                              final c = AssistantCustomLlm(
                                baseUrl: url.text,
                                apiKey: key.text,
                                model: model.text,
                              );
                              final nextModels =
                                  _baseModels.selectAssistantModel(
                                selectedAssistantModel,
                              );
                              await c.save();
                              await nextModels.save();
                              if (!mounted) return;
                              setState(() {
                                _custom = c;
                                _baseModels = nextModels;
                              });
                              if (ctx.mounted) Navigator.of(ctx).pop();
                            },
                            child: const Text('保存'),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
      },
    ).whenComplete(() {
      url.dispose();
      key.dispose();
      model.dispose();
    });
  }
}

// ======================================================================
// Small widgets
// ======================================================================

class _AssistantAvatar extends StatelessWidget {
  final double size;
  final CelstPalette palette;
  const _AssistantAvatar({required this.size, required this.palette});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [palette.indigo, palette.accent],
        ),
      ),
      child: Icon(Icons.auto_awesome_rounded,
          size: size * 0.5, color: Colors.white),
    );
  }
}

class _HeaderAction extends StatelessWidget {
  final IconData icon;
  final String tooltip;
  final Color color;
  final VoidCallback onTap;
  const _HeaderAction({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.color,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: tooltip,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () {
          triggerIosHaptic(selection: true);
          onTap();
        },
        child: SizedBox(
          width: 44,
          height: 44,
          child: Center(child: Icon(icon, size: 22, color: color)),
        ),
      ),
    );
  }
}

class _CircleIconButton extends StatelessWidget {
  final IconData icon;
  final String tooltip;
  final Color background;
  final Color foreground;
  final Color border;
  final VoidCallback onTap;
  const _CircleIconButton({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.background,
    required this.foreground,
    required this.border,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: tooltip,
      child: PressableScale(
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onTap,
          child: Container(
            width: 40,
            height: 40,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: background,
              border: Border.all(color: border, width: 0.8),
            ),
            child: Icon(icon, size: 20, color: foreground),
          ),
        ),
      ),
    );
  }
}

class _SendButton extends StatelessWidget {
  final IconData icon;
  final String tooltip;
  final Color fill;
  final VoidCallback? onTap;
  const _SendButton({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.fill,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: onTap != null,
      label: tooltip,
      child: PressableScale(
        enabled: onTap != null,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onTap,
          child: SizedBox(
            width: 44,
            height: 44,
            child: Center(
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 160),
                width: 34,
                height: 34,
                decoration: BoxDecoration(shape: BoxShape.circle, color: fill),
                child: Icon(icon, size: 20, color: Colors.white),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _QuickChip extends StatelessWidget {
  final String label;
  final CelstPalette palette;
  final VoidCallback onTap;
  const _QuickChip({
    required this.label,
    required this.palette,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return PressableScale(
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
          decoration: BoxDecoration(
            color: palette.accentSoft,
            borderRadius: BorderRadius.circular(IosRadius.capsule),
            border: Border.all(color: palette.accentBorder, width: 0.8),
          ),
          child: CelstOpticalText(
            label,
            style: IosText.subheadline(color: palette.accent),
          ),
        ),
      ),
    );
  }
}

class _MessageBubble extends StatelessWidget {
  final AssistantMessage message;
  final CelstPalette palette;
  final bool streaming;
  final bool reduceMotion;
  final double maxBubbleWidth;
  final VoidCallback? onRetry;

  const _MessageBubble({
    super.key,
    required this.message,
    required this.palette,
    required this.streaming,
    required this.reduceMotion,
    required this.maxBubbleWidth,
    this.onRetry,
  });

  @override
  Widget build(BuildContext context) {
    final p = palette;
    final isUser = message.isUser;
    final shown = isUser ? message.content : stripAssistantActions(message.content);
    final textColor = isUser
        ? Colors.white
        : (message.isError ? p.redText : p.label);
    final baseStyle = IosText.body(color: textColor);

    Widget body;
    if (!isUser && shown.isEmpty && streaming) {
      body = _TypingDots(color: p.secondaryLabel, reduceMotion: reduceMotion);
    } else {
      body = SelectableText.rich(
        isUser
            ? TextSpan(text: shown, style: baseStyle)
            : renderAssistantRichText(shown, baseStyle, p),
      );
    }

    final bubble = Container(
      constraints: BoxConstraints(maxWidth: maxBubbleWidth),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        gradient: isUser
            ? LinearGradient(
                begin: Alignment.topCenter,
                end: Alignment.bottomCenter,
                colors: [p.accent, p.accentDark],
              )
            : null,
        color: isUser
            ? null
            : (message.isError ? p.redBg : p.surface),
        border: isUser
            ? null
            : Border.all(
                color: message.isError ? p.redBorder : p.border,
                width: 0.8,
              ),
        borderRadius: BorderRadius.only(
          topLeft: const Radius.circular(IosRadius.md + 2),
          topRight: const Radius.circular(IosRadius.md + 2),
          bottomLeft: Radius.circular(isUser ? IosRadius.md + 2 : 6),
          bottomRight: Radius.circular(isUser ? 6 : IosRadius.md + 2),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          body,
          if (onRetry != null) ...[
            const SizedBox(height: 6),
            GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: onRetry,
              child: SizedBox(
                height: 32,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.refresh_rounded, size: 16, color: p.accent),
                    const SizedBox(width: 4),
                    Text('重试', style: IosText.subheadline(color: p.accent)),
                  ],
                ),
              ),
            ),
          ],
        ],
      ),
    );

    if (isUser) {
      return Align(alignment: Alignment.centerRight, child: bubble);
    }
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _AssistantAvatar(size: 30, palette: p),
        const SizedBox(width: 10),
        Flexible(child: bubble),
      ],
    );
  }
}

final RegExp _inlineRe = RegExp(r'(\*\*[^*\n]+\*\*|`[^`\n]+`)');

/// Tiny markdown subset: `**bold**`, `` `code` ``, `- ` bullets and `#` headings.
TextSpan renderAssistantRichText(
    String text, TextStyle base, CelstPalette p) {
  final spans = <InlineSpan>[];
  final lines = text.split('\n');
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i];
    var style = base;
    final bullet = RegExp(r'^\s*[-*]\s+').firstMatch(line);
    if (bullet != null) {
      line = '•  ${line.substring(bullet.end)}';
    }
    final heading = RegExp(r'^#{1,6}\s+').firstMatch(line);
    if (heading != null) {
      line = line.substring(heading.end);
      style = base.copyWith(fontWeight: FontWeight.w700);
    }
    var cursor = 0;
    for (final m in _inlineRe.allMatches(line)) {
      if (m.start > cursor) {
        spans.add(TextSpan(text: line.substring(cursor, m.start), style: style));
      }
      final tok = m.group(0)!;
      if (tok.startsWith('**')) {
        spans.add(TextSpan(
          text: tok.substring(2, tok.length - 2),
          style: style.copyWith(fontWeight: FontWeight.w700),
        ));
      } else {
        spans.add(TextSpan(
          text: tok.substring(1, tok.length - 1),
          style: style.copyWith(
            backgroundColor: p.tertiaryFill,
            color: p.accent,
          ),
        ));
      }
      cursor = m.end;
    }
    if (cursor < line.length) {
      spans.add(TextSpan(text: line.substring(cursor), style: style));
    }
    if (i < lines.length - 1) spans.add(TextSpan(text: '\n', style: base));
  }
  return TextSpan(style: base, children: spans);
}

class _TypingDots extends StatefulWidget {
  final Color color;
  final bool reduceMotion;
  const _TypingDots({required this.color, required this.reduceMotion});

  @override
  State<_TypingDots> createState() => _TypingDotsState();
}

class _TypingDotsState extends State<_TypingDots>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctl = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1100),
  );

  @override
  void initState() {
    super.initState();
    if (!widget.reduceMotion) _ctl.repeat();
  }

  @override
  void dispose() {
    _ctl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 24,
      width: 44,
      child: AnimatedBuilder(
        animation: _ctl,
        builder: (_, __) => Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            for (var i = 0; i < 3; i++)
              Opacity(
                opacity: widget.reduceMotion
                    ? 0.6
                    : 0.25 +
                        0.75 *
                            (0.5 +
                                0.5 *
                                    math.sin(
                                        (_ctl.value * 2 * math.pi) - i * 1.1)),
                child: Container(
                  width: 8,
                  height: 8,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: widget.color,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}
