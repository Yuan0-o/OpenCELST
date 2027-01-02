import 'dart:async';
import 'dart:math' as math;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:image_picker/image_picker.dart';

import '../../core/ai/assistant_attachment.dart';
import '../../core/ai/assistant_chat_controller.dart';
import '../../core/ai/assistant_service.dart';
import '../../core/ai/assistant_store.dart';
import '../../core/ai/assistant_uploader.dart';
import '../../core/ai/base_model_settings.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/history/exam_history_store.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/assistant_attachment_preview.dart';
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

  /// Mobile platforms (both mobile Web and native Android/iOS) insert a newline
  /// on Enter; desktop platforms (both desktop Web and native Windows/macOS/Linux)
  /// send on Enter and insert a newline on Shift+Enter.
  @visibleForTesting
  static bool isMobileEnterPlatform([TargetPlatform? platform]) {
    final p = platform ?? defaultTargetPlatform;
    return p == TargetPlatform.android || p == TargetPlatform.iOS;
  }

  final AuthController? authController;
  final ExamHistoryStore? historyStore;
  final AssistantStore? store;
  final AssistantChatController? controller;
  final AssistantConversation? initialConversation;
  final ValueChanged<AssistantConversation>? onConversationChanged;

  /// Called for `[[goto:home|training|history|account|settings]]` replies after user confirmation.
  final ValueChanged<String>? onNavigate;
  final AssistantService? service;
  final bool isActive;
  final int activationSeq;

  const AssistantTabView({
    super.key,
    this.authController,
    this.historyStore,
    this.store,
    this.controller,
    this.initialConversation,
    this.onConversationChanged,
    this.onNavigate,
    this.service,
    this.isActive = false,
    this.activationSeq = 0,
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

  AssistantStore? _localStore;
  AssistantStore get _store =>
      widget.store ?? (_localStore ??= AssistantStore());
  AssistantChatController? _localController;
  AssistantChatController get _controller =>
      widget.controller ??
      (_localController ??= AssistantChatController(
        store: _store,
        authController: widget.authController,
        historyStore: widget.historyStore,
        serviceOverride: widget.service,
      ));
  final ImagePicker _imagePicker = ImagePicker();
  final List<AssistantAttachmentDraft> _draftAttachments = [];
  int _attSeq = 0;

  bool get _hasBlockingAttachment => _draftAttachments.any(
        (d) =>
            d.status == AssistantAttachmentStatus.queued ||
            d.status == AssistantAttachmentStatus.uploading ||
            d.status == AssistantAttachmentStatus.failed,
      );

  final TextEditingController _input = TextEditingController();
  final FocusNode _inputFocus = FocusNode();
  bool _wasComposing = false;
  DateTime? _lastComposingEndAt;
  final ScrollController _scroll = ScrollController();
  final ValueNotifier<bool> _showJump = ValueNotifier<bool>(false);

  AssistantService? _service;
  AssistantCustomLlm _custom = const AssistantCustomLlm();
  BaseModelSettings _baseModels = const BaseModelSettings();
  AssistantConversation? _current;
  String? _boundUserId;

  bool _follow = true;
  bool _reduceMotion = false;
  Timer? _syncTimer;

  bool get _streaming => _controller.isStreaming(_current?.id);
  String? get _streamStatusText => _controller.statusTextFor(_current?.id);

  AuthController? get _auth => widget.authController;

  bool get _isMobileEnterPlatform => AssistantTabView.isMobileEnterPlatform();

  @override
  void initState() {
    super.initState();
    _inputFocus.onKeyEvent = _onKey;
    _input.addListener(() {
      final value = _input.value;
      final comp = value.composing;
      final isComposing = comp.isValid && !comp.isCollapsed;
      if (_wasComposing && !isComposing) {
        _lastComposingEndAt = DateTime.now();
      }
      _wasComposing = isComposing;
      if (!isComposing && value.text.isNotEmpty) {
        unawaited(GlyphGuard.ensure(value.text));
      }
    });
    _auth?.addListener(_onAuthChanged);
    widget.historyStore?.addListener(_onHistoryChanged);
    AssistantCustomLlm.changes.addListener(_onCustomLlmChanged);
    BaseModelSettings.changes.addListener(_onBaseModelsChanged);
    _controller.addListener(_onControllerChanged);
    _store.addListener(_onStoreChanged);
    _controller.onReplyCompleted = _handleReplyCompleted;
    _controller.attachView();
    unawaited(_loadCustom());
    unawaited(_loadBaseModels());
    _onAuthChanged();
    _updateSyncTimer();
  }

  void _updateSyncTimer() {
    final shouldPoll = widget.isActive && _auth?.user != null;
    if (shouldPoll) {
      _syncTimer ??= Timer.periodic(const Duration(seconds: 12), (_) {
        if (!mounted || !widget.isActive || _auth?.user == null) return;
        unawaited(_store.syncFromServer());
      });
    } else {
      _syncTimer?.cancel();
      _syncTimer = null;
    }
  }

  @override
  void didUpdateWidget(covariant AssistantTabView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      final oldCtl = oldWidget.controller ?? _localController;
      if (oldCtl != null) {
        oldCtl.removeListener(_onControllerChanged);
        if (oldCtl.onReplyCompleted == _handleReplyCompleted) {
          oldCtl.onReplyCompleted = null;
        }
        oldCtl.detachView();
      }
      _controller.addListener(_onControllerChanged);
      _controller.onReplyCompleted = _handleReplyCompleted;
      _controller.attachView();
    }
    if (oldWidget.authController != widget.authController) {
      oldWidget.authController?.removeListener(_onAuthChanged);
      widget.authController?.addListener(_onAuthChanged);
      _service = null;
      _localController?.updateDependencies(
        authController: widget.authController,
        historyStore: widget.historyStore,
      );
      _onAuthChanged();
    } else if (oldWidget.historyStore != widget.historyStore) {
      _localController?.updateDependencies(
        authController: widget.authController,
        historyStore: widget.historyStore,
      );
    }
    if (oldWidget.store != widget.store) {
      (oldWidget.store ?? _localStore)?.removeListener(_onStoreChanged);
      _store.addListener(_onStoreChanged);
    }
    if ((widget.isActive && !oldWidget.isActive) ||
        widget.activationSeq != oldWidget.activationSeq) {
      if (_auth?.user != null) {
        unawaited(_store.syncFromServer());
      }
    }
    if (oldWidget.isActive != widget.isActive ||
        oldWidget.authController != widget.authController) {
      _updateSyncTimer();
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
    _syncTimer?.cancel();
    _syncTimer = null;
    _auth?.removeListener(_onAuthChanged);
    _store.removeListener(_onStoreChanged);
    widget.historyStore?.removeListener(_onHistoryChanged);
    final ctl = widget.controller ?? _localController;
    if (ctl != null) {
      ctl.removeListener(_onControllerChanged);
      if (ctl.onReplyCompleted == _handleReplyCompleted) {
        ctl.onReplyCompleted = null;
      }
      ctl.detachView();
    }
    _localController?.dispose();
    _localStore?.dispose();
    _input.dispose();
    _inputFocus.dispose();
    _scroll.dispose();
    _showJump.dispose();
    super.dispose();
  }

  void _onControllerChanged() {
    if (!mounted) return;
    setState(() {});
    _scheduleScroll();
  }

  void _onStoreChanged() {
    if (!mounted) return;
    final cur = _current;
    if (cur != null && !_controller.isStreaming(cur.id)) {
      AssistantConversation? remote;
      for (final c in _store.conversations) {
        if (c.id == cur.id) {
          remote = c;
          break;
        }
      }
      if (remote != null && remote.updatedAt.isAfter(cur.updatedAt)) {
        _current = remote;
        _controller.setCurrentConversation(remote);
        widget.onConversationChanged?.call(remote);
      }
    }
    setState(() {});
  }

  void _handleReplyCompleted(String conversationId, String fullText) {
    if (!mounted || conversationId != _current?.id) return;
    _runActions(fullText);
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

  String _boundUsername = '';

  void _onAuthChanged() {
    final uid = _auth?.user?.userId;
    final uname = _auth?.user?.username ?? '';
    if (uid == null || uid.isEmpty) {
      if (_boundUserId != null) {
        _localController?.stopAllForLogout();
        setState(() {
          _boundUserId = null;
          _boundUsername = '';
          _current = null;
        });
      }
      return;
    }
    if (uid == _boundUserId) {
      // Live nickname refresh (Item #17): re-render greeting when username changes!
      if (uname != _boundUsername) {
        _boundUsername = uname;
        final conv = _current;
        if (conv != null && !conv.hasUserMessage) {
          final greeting = _makeGreeting();
          setState(() {
            if (conv.messages.isEmpty) {
              conv.messages.add(greeting);
            } else {
              conv.messages[0] = greeting;
            }
          });
        } else {
          setState(() {});
        }
      }
      return;
    }
    _boundUserId = uid;
    _boundUsername = uname;
    unawaited(_initForUser(uid));
  }

  Future<void> _initForUser(String uid) async {
    await _controller.bindUser(uid);
    if (!mounted || _boundUserId != uid) return;
    final conv = _controller.currentConversation ??
        widget.initialConversation ??
        _newConversation();
    _controller.setCurrentConversation(conv);
    setState(() => _current = conv);
    widget.onConversationChanged?.call(conv);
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

  AssistantCustomLlm _effectiveCustomForAssistant() {
    if (BaseModelCatalog.isCustomModelId(_baseModels.assistantModelId) &&
        _custom.isActive &&
        _custom.apiKey.trim().isNotEmpty) {
      return _custom.copyWith(
        enabled: true,
        model: BaseModelCatalog.extractCustomModelName(
          _baseModels.assistantModelId,
        ),
      );
    }
    if (BaseModelCatalog.isCustomModelId(_baseModels.assistantModelId)) {
      return const AssistantCustomLlm(enabled: false);
    }
    if (_baseModels.assistantModelId == BaseModelCatalog.sparkId) {
      return const AssistantCustomLlm(enabled: false);
    }
    return const AssistantCustomLlm(enabled: false);
  }

  String _activeAssistantModelLabel() {
    if (BaseModelCatalog.isCustomModelId(_baseModels.assistantModelId) &&
        _custom.isActive &&
        _custom.apiKey.trim().isNotEmpty) {
      return BaseModelCatalog.extractCustomModelName(
        _baseModels.assistantModelId,
      );
    }
    return BaseModelCatalog.displayNameFor(
      _baseModels.assistantModelId,
      BaseModelCatalog.builtinModels,
    );
  }

  // ---------------------------------------------------------------- sending

  Future<void> _pickAttachmentsSheet() async {
    if (_draftAttachments.length >= kMaxAssistantAttachments) {
      CelstToast.show(context, '每次最多只能添加 $kMaxAssistantAttachments 个附件');
      return;
    }
    final p = CelstColors.of(context);
    final choice = await showCelstSheet<String>(
      context: context,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '添加附件',
              textAlign: TextAlign.center,
              style: IosText.headline(color: p.label),
            ),
            const SizedBox(height: 12),
            CelstGroupedList(
              children: [
                CelstGroupedRow(
                  icon: Icons.photo_library_rounded,
                  iconBg: p.green,
                  title: '选择照片',
                  onTap: () => Navigator.of(ctx).pop('gallery'),
                ),
                CelstGroupedRow(
                  icon: Icons.photo_camera_rounded,
                  iconBg: p.accent,
                  title: '拍照',
                  onTap: () => Navigator.of(ctx).pop('camera'),
                ),
                CelstGroupedRow(
                  icon: Icons.attach_file_rounded,
                  iconBg: p.indigo,
                  title: '选择文件',
                  onTap: () => Navigator.of(ctx).pop('file'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
    if (choice == null || !mounted) return;
    try {
      if (choice == 'gallery' || choice == 'camera') {
        if (!kIsWeb &&
            (defaultTargetPlatform == TargetPlatform.windows ||
                defaultTargetPlatform == TargetPlatform.linux ||
                defaultTargetPlatform == TargetPlatform.macOS)) {
          await _pickFilesViaFilePicker(type: FileType.image);
          return;
        }
        final src = choice == 'camera' ? ImageSource.camera : ImageSource.gallery;
        final xfile = await _imagePicker.pickImage(source: src, imageQuality: 85);
        if (xfile == null || !mounted) return;
        final bytes = await xfile.readAsBytes();
        final mime = xfile.mimeType?.isNotEmpty == true
            ? xfile.mimeType!
            : _guessMime(xfile.name);
        _enqueueDraftAttachment(xfile.name, mime, bytes);
      } else {
        await _pickFilesViaFilePicker(type: FileType.any);
      }
    } catch (_) {
      if (!mounted) return;
      CelstToast.show(context, '无法读取所选文件或权限未开启');
    }
  }

  Future<void> _pickFilesViaFilePicker({required FileType type}) async {
    final files = await FilePicker.pickFiles(type: type);
    if (files.isEmpty || !mounted) return;
    final room = kMaxAssistantAttachments - _draftAttachments.length;
    for (final f in files.take(room)) {
      final bytes = await f.readAsBytes();
      if (bytes.isEmpty) continue;
      _enqueueDraftAttachment(f.name, _guessMime(f.name), bytes);
    }
    if (files.length > room) {
      CelstToast.show(context, '每次最多只能添加 $kMaxAssistantAttachments 个附件');
    }
  }

  String _guessMime(String filename) {
    final lower = filename.toLowerCase();
    if (lower.endsWith('.png')) return 'image/png';
    if (lower.endsWith('.jpg') || lower.endsWith('.jpeg')) return 'image/jpeg';
    if (lower.endsWith('.webp')) return 'image/webp';
    if (lower.endsWith('.gif')) return 'image/gif';
    if (lower.endsWith('.pdf')) return 'application/pdf';
    if (lower.endsWith('.md')) return 'text/markdown';
    if (lower.endsWith('.json')) return 'application/json';
    if (lower.endsWith('.csv')) return 'text/csv';
    if (lower.endsWith('.txt') || lower.endsWith('.log')) return 'text/plain';
    return 'application/octet-stream';
  }

  void _enqueueDraftAttachment(String name, String mimeType, Uint8List bytes) {
    if (_draftAttachments.length >= kMaxAssistantAttachments) {
      CelstToast.show(context, '每次最多只能添加 $kMaxAssistantAttachments 个附件');
      return;
    }
    if (bytes.length > kMaxAssistantAttachmentBytes) {
      CelstToast.show(context, '单个附件不能超过 20 MB');
      return;
    }
    final draft = AssistantAttachmentDraft(
      localId: 'att_${DateTime.now().millisecondsSinceEpoch}_${++_attSeq}',
      name: name,
      mimeType: mimeType,
      bytes: bytes,
      status: AssistantAttachmentStatus.uploading,
      progress: 0.02,
    );
    setState(() => _draftAttachments.add(draft));
    _startUploadDraft(draft);
  }

  void _startUploadDraft(AssistantAttachmentDraft draft) {
    final auth = _auth;
    if (auth == null || auth.user == null) {
      setState(() {
        draft.status = AssistantAttachmentStatus.failed;
        draft.error = '请先登录';
        draft.cancelFn = null;
      });
      return;
    }
    setState(() {
      draft.status = AssistantAttachmentStatus.uploading;
      draft.progress = 0.02;
      draft.error = null;
    });
    final handle = uploadAssistantAttachment(
      uploadUrl: '${auth.apiBaseUrl}/api/assistant/attachments/upload',
      filename: draft.name,
      mimeType: draft.mimeType,
      bytes: draft.bytes,
      authToken: auth.activeToken,
      onProgress: (prog) {
        if (!mounted || !_draftAttachments.contains(draft)) return;
        setState(() => draft.progress = prog);
      },
      onUnauthorized: ({message, code}) => unawaited(
        auth.handleUnauthorizedResponse(message: message, code: code),
      ),
    );
    draft.cancelFn = handle.cancel;
    unawaited(
      handle.future.then((att) {
        if (!mounted || !_draftAttachments.contains(draft)) return;
        AssistantAttachmentCache.instance.put(att.id, draft.bytes);
        final enriched = att.isImage
            ? att
            : att.copyWith(
                localTextContext: _maybeExtractLocalTextOnly(
                  name: draft.name,
                  mimeType: att.mimeType,
                  bytes: draft.bytes,
                ),
              );
        setState(() {
          draft.uploaded = enriched;
          draft.progress = 1.0;
          draft.status = AssistantAttachmentStatus.uploaded;
          draft.cancelFn = null;
        });
      }).catchError((Object e) {
        if (!mounted || !_draftAttachments.contains(draft)) return;
        setState(() {
          draft.status = AssistantAttachmentStatus.failed;
          draft.error = e.toString().replaceFirst('Bad state: ', '');
          draft.cancelFn = null;
        });
      }),
    );
  }

  String? _maybeExtractLocalTextOnly({
    required String name,
    required String mimeType,
    required Uint8List bytes,
  }) {
    final lowerMime = mimeType.split(';').first.trim().toLowerCase();
    final ctx = extractLocalAttachmentContext(
      name: name,
      mimeType: lowerMime,
      bytes: bytes,
    );
    if (ctx.startsWith('[附件文件：')) return ctx;
    return null;
  }

  void _removeDraftAttachment(AssistantAttachmentDraft draft) {
    draft.cancelFn?.call();
    final serverId = draft.uploaded?.id;
    if (serverId != null && serverId.isNotEmpty) {
      AssistantAttachmentCache.instance.remove(serverId);
      if (!serverId.startsWith('local_')) {
        unawaited(_svc?.deleteAttachment(serverId));
      }
    }
    setState(() => _draftAttachments.remove(draft));
  }

  Future<void> _send(String raw) async {
    final text = raw.trim();
    final conv = _current;
    if (_streaming || conv == null || _svc == null) return;
    if (_hasBlockingAttachment) {
      CelstToast.show(context, '请等待所有附件上传完成后再发送');
      return;
    }
    final readyAttachments = _draftAttachments
        .where((d) => d.isReady)
        .map((d) => d.uploaded!)
        .toList(growable: false);
    if (text.isEmpty && readyAttachments.isEmpty) return;
    _input.value = const TextEditingValue(
      text: '',
      selection: TextSelection.collapsed(offset: 0),
      composing: TextRange.empty,
    );
    setState(() {
      _draftAttachments.clear();
      _follow = true;
    });
    _controller.setCurrentConversation(conv);
    widget.onConversationChanged?.call(conv);
    unawaited(
      _controller.sendMessage(
        conversation: conv,
        text: text,
        attachments: readyAttachments,
        custom: _effectiveCustomForAssistant(),
        modelId: _baseModels.assistantModelId,
      ),
    );
    _scheduleScroll(force: true);
  }

  void _runActions(String full) {
    final actions = parseAssistantActions(full);
    if (actions.isEmpty || !mounted) return;
    final a = actions.first;
    // Never jump to the in-app browser automatically; silent web lookup runs on the backend.
    if (a.kind == 'goto' && widget.onNavigate != null) {
      final label = switch (a.value) {
        'home' => '首页',
        'training' => '板块特训',
        'training_part_a' => 'Part A 模仿朗读特训',
        'training_part_b' => 'Part B 角色扮演特训',
        'training_part_c' => 'Part C 故事复述特训',
        'history' => '历史成绩',
        'account' => '账号',
        'settings' => '设置',
        _ => '',
      };
      if (label.isEmpty) return;
      unawaited(
        showDialog<bool>(
          context: context,
          builder: (ctx) {
            final p = CelstColors.of(ctx);
            return CelstAlertDialog(
              title: Text('前往页面', style: IosText.headline(color: p.label)),
              content: Text(
                'Aure 想要带你前往「$label」，是否前往？',
                textAlign: TextAlign.center,
                style: IosText.subheadline(color: p.secondaryLabel),
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('留在这里'),
                  onPressed: () => Navigator.of(ctx).pop(false),
                ),
                CelstAlertAction(
                  label: const Text('前往'),
                  isDefault: true,
                  onPressed: () => Navigator.of(ctx).pop(true),
                ),
              ],
            );
          },
        ).then((confirmed) {
          if (confirmed == true && mounted) {
            widget.onNavigate?.call(a.value);
          }
        }),
      );
    }
  }

  /// User tapped stop: keep what has been revealed and cancel the server run.
  void _stop() {
    final conv = _current;
    if (!_streaming || conv == null) return;
    final restored = _controller.stopConversation(conv.id);
    if (restored != null && restored.isNotEmpty) {
      _input.text = restored;
    }
  }

  void _retry() {
    final conv = _current;
    if (conv == null || _streaming || _svc == null) return;
    if (conv.messages.isEmpty || !conv.messages.last.isError) return;
    _follow = true;
    _controller.retryLastError(
      conversation: conv,
      custom: _effectiveCustomForAssistant(),
      modelId: _baseModels.assistantModelId,
    );
    _scheduleScroll(force: true);
  }

  void _newChat() {
    final cur = _current;
    if (cur != null && !cur.hasUserMessage && !_streaming) {
      // Already a fresh conversation – just refresh the greeting.
      setState(() => cur.messages[0] = _makeGreeting());
      return;
    }
    if (cur != null && cur.hasUserMessage) unawaited(_store.save(cur));
    final next = _newConversation();
    _controller.setCurrentConversation(next);
    setState(() {
      _current = next;
      _follow = true;
    });
    widget.onConversationChanged?.call(next);
    _scheduleScroll(force: true);
  }

  void _openConversation(AssistantConversation c) {
    if (c.id == _current?.id) return;
    final cur = _current;
    if (cur != null && cur.hasUserMessage) unawaited(_store.save(cur));
    _controller.setCurrentConversation(c);
    setState(() {
      _current = c;
      _follow = true;
    });
    widget.onConversationChanged?.call(c);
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
    _controller.reduceMotion = _reduceMotion;
    final conv = _current;
    if (_auth?.user == null || conv == null) {
      return _buildLocked(context, p);
    }
    return Column(
      children: [
        _buildHeader(context, p),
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

  Widget _buildHeroHeader(
    BuildContext context,
    CelstPalette p, {
    required String subtitle,
    Widget? trailing,
  }) {
    final tabPad = celstTabScrollPadding(context);
    return Padding(
      padding: EdgeInsets.fromLTRB(
        tabPad.left,
        tabPad.top,
        tabPad.right,
        IosSpacing.s8,
      ),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: CelstTabHeroCard(
            leading: CelstTabHeroBadge.icon(
              icon: Icons.auto_awesome_rounded,
              gradientColors: [p.indigo, p.accent],
            ),
            title: 'Aure',
            subtitle: subtitle,
            trailing: trailing,
          ),
        ),
      ),
    );
  }

  Widget _buildLocked(BuildContext context, CelstPalette p) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildHeroHeader(context, p, subtitle: 'AI 学习助手'),
        Expanded(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(IosSpacing.s32),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text('登录后即可使用 Aure',
                      style: IosText.title3(color: p.label)),
                  const SizedBox(height: IosSpacing.s8),
                  Text(
                    'Aure 会结合你的历史成绩，给出个性化的学习建议',
                    textAlign: TextAlign.center,
                    style: IosText.subheadline(color: p.secondaryLabel),
                  ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildHeader(BuildContext context, CelstPalette p) {
    final activeModelLabel = _activeAssistantModelLabel();
    return _buildHeroHeader(
      context,
      p,
      subtitle: activeModelLabel,
      trailing: GlassSurface(
        material: GlassMaterial.thin,
        shape: StadiumBorder(
          side: BorderSide(
            color: p.isDark
                ? Colors.white.withValues(alpha: 0.16)
                : Colors.white.withValues(alpha: 0.80),
            width: 0.75,
          ),
        ),
        elevated: true,
        sheen: false,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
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
              icon: Icons.swap_horiz_rounded,
              tooltip: '切换模型',
              color: p.accent,
              onTap: _showModelSwitcher,
            ),
          ],
        ),
      ),
    );
  }

  bool _sameAssistantGroup(AssistantMessage a, AssistantMessage b) {
    if (a.isUser ||
        b.isUser ||
        a.isGreeting ||
        b.isGreeting ||
        a.isError ||
        b.isError) {
      return false;
    }
    return a.groupId != null && a.groupId == b.groupId;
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
            final isFirstInGroup = i == 0 || !_sameAssistantGroup(msgs[i - 1], m);
            final isLastInGroup = isLast || !_sameAssistantGroup(m, msgs[i + 1]);
            final streamingThis = _streaming && isLast && !m.isUser;
            return Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: maxW),
                child: Padding(
                  padding: EdgeInsets.only(bottom: isLastInGroup ? 14 : 6),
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
                        showAvatar: isFirstInGroup,
                        isFirstInGroup: isFirstInGroup,
                        isLastInGroup: isLastInGroup,
                        onOpenAttachment: (att) {
                          final auth = _auth;
                          if (auth == null) return;
                          unawaited(
                            showAssistantAttachmentPreview(
                              context,
                              attachment: att,
                              apiBaseUrl: auth.apiBaseUrl,
                              authToken: auth.activeToken,
                              localBytes: AssistantAttachmentCache.instance.get(att.id),
                            ),
                          );
                        },
                        onRetry: (m.isError && isLast && !_streaming)
                            ? _retry
                            : null,
                      ),
                      if (m.isGreeting && !conv.hasUserMessage) ...[
                        const SizedBox(height: IosSpacing.s12),
                        Padding(
                          padding: const EdgeInsets.only(left: 40),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              for (var qi = 0; qi < _quickPrompts.length; qi++) ...[
                                _QuickChip(
                                  label: _quickPrompts[qi],
                                  palette: p,
                                  onTap: () => _send(_quickPrompts[qi]),
                                ),
                                if (qi < _quickPrompts.length - 1)
                                  const SizedBox(height: 8),
                              ],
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
    final desktop = isDesktopLandscape(context);
    final bottom = desktop
        ? MediaQuery.paddingOf(context).bottom + 14.0
        : floatingNavBottomClearance(context);
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 4, 16, bottom),
      child: Center(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_draftAttachments.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final d in _draftAttachments)
                        GlassSurface(
                          material: GlassMaterial.thin,
                          shape: CelstShape.squircle(IosRadius.sm),
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              GestureDetector(
                                behavior: HitTestBehavior.opaque,
                                onTap: () {
                                  final auth = _auth;
                                  if (auth == null) return;
                                  final previewAtt = d.uploaded ??
                                      AssistantAttachment(
                                        id: d.localId,
                                        name: d.name,
                                        mimeType: d.mimeType,
                                        size: d.size,
                                        isImage: d.isImage,
                                        url: '',
                                        downloadUrl: '',
                                      );
                                  unawaited(
                                    showAssistantAttachmentPreview(
                                      context,
                                      attachment: previewAtt,
                                      apiBaseUrl: auth.apiBaseUrl,
                                      authToken: auth.activeToken,
                                      localBytes: d.bytes,
                                    ),
                                  );
                                },
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    if (d.status == AssistantAttachmentStatus.uploading)
                                      SizedBox(
                                        width: 14,
                                        height: 14,
                                        child: CircularProgressIndicator(
                                          value: d.progress.clamp(0.05, 1.0),
                                          strokeWidth: 2,
                                          color: p.accent,
                                          backgroundColor: p.fill,
                                        ),
                                      )
                                    else if (d.status == AssistantAttachmentStatus.failed)
                                      Icon(Icons.error_outline_rounded, size: 15, color: p.red)
                                    else
                                      Icon(
                                        d.isImage
                                            ? Icons.image_rounded
                                            : Icons.insert_drive_file_rounded,
                                        size: 15,
                                        color: p.accent,
                                      ),
                                    const SizedBox(width: 6),
                                    ConstrainedBox(
                                      constraints: const BoxConstraints(maxWidth: 130),
                                      child: Text(
                                        d.status == AssistantAttachmentStatus.uploading
                                            ? '${d.name} ${(d.progress * 100).round()}%'
                                            : (d.status == AssistantAttachmentStatus.failed
                                                ? '${d.name} 失败'
                                                : d.name),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: IosText.caption2(
                                          color: d.status == AssistantAttachmentStatus.failed
                                              ? p.redText
                                              : p.label,
                                        ).copyWith(fontFeatures: IosText.tabular),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              if (d.status == AssistantAttachmentStatus.failed) ...[
                                const SizedBox(width: 4),
                                GestureDetector(
                                  onTap: () => _startUploadDraft(d),
                                  child: Icon(Icons.refresh_rounded, size: 15, color: p.accent),
                                ),
                              ],
                              const SizedBox(width: 4),
                              GestureDetector(
                                onTap: () => _removeDraftAttachment(d),
                                child: Icon(Icons.close_rounded, size: 15, color: p.secondaryLabel),
                              ),
                            ],
                          ),
                        ),
                    ],
                  ),
                ),
              if (_streamStatusText != null && _streaming)
                Padding(
                  padding: const EdgeInsets.only(left: 6, bottom: 4),
                  child: Text(
                    _streamStatusText!,
                    style: IosText.caption2(color: p.secondaryLabel),
                  ),
                ),
              Container(
                key: AssistantTabView.composerKey,
                decoration: BoxDecoration(
                  color: p.surface,
                  borderRadius: BorderRadius.circular(IosRadius.lg),
                  border: Border.all(color: p.border, width: 0.8),
                ),
                padding: const EdgeInsets.fromLTRB(4, 4, 6, 4),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    IconButton(
                      tooltip: '添加附件',
                      onPressed: _streaming ? null : _pickAttachmentsSheet,
                      icon: Icon(
                        Icons.add_circle_outline_rounded,
                        size: 22,
                        color: _draftAttachments.length >= kMaxAssistantAttachments
                            ? p.tertiaryLabel
                            : p.secondaryLabel,
                      ),
                    ),
                    Expanded(
                      child: TextField(
                        controller: _input,
                        focusNode: _inputFocus,
                        minLines: 1,
                        maxLines: 5,
                        autocorrect: true,
                        enableSuggestions: true,
                        enableIMEPersonalizedLearning: true,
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
                          hintText: '问问 Aure…',
                          hintStyle: IosText.body(color: p.tertiaryLabel),
                          contentPadding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 11,
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 4),
                    ValueListenableBuilder<TextEditingValue>(
                      valueListenable: _input,
                      builder: (_, v, __) {
                        final hasReadyAtt =
                            _draftAttachments.any((d) => d.isReady);
                        final can = !_hasBlockingAttachment &&
                            (v.text.trim().isNotEmpty || hasReadyAtt);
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
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  KeyEventResult _onKey(FocusNode node, KeyEvent e) {
    if (_isMobileEnterPlatform) return KeyEventResult.ignored;
    // Never hijack Windows/desktop IME process keys or synthetic commit events.
    if (e.logicalKey == LogicalKeyboardKey.process || e.synthesized) {
      return KeyEventResult.ignored;
    }
    if (e.logicalKey != LogicalKeyboardKey.enter &&
        e.logicalKey != LogicalKeyboardKey.numpadEnter) {
      return KeyEventResult.ignored;
    }
    if (HardwareKeyboard.instance.isShiftPressed) {
      return KeyEventResult.ignored;
    }
    final comp = _input.value.composing;
    if (comp.isValid && !comp.isCollapsed) {
      return KeyEventResult.ignored;
    }
    final endedAt = _lastComposingEndAt;
    if (endedAt != null &&
        DateTime.now().difference(endedAt).inMilliseconds < 300) {
      return KeyEventResult.ignored;
    }
    if (e is KeyRepeatEvent) {
      return KeyEventResult.handled;
    }
    if (e is! KeyDownEvent) {
      return KeyEventResult.ignored;
    }
    final textToSend = _input.text;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final latestComp = _input.value.composing;
      if (latestComp.isValid && !latestComp.isCollapsed) return;
      unawaited(_send(textToSend));
    });
    return KeyEventResult.handled;
  }

  // ----------------------------------------------------------------- sheets

  String _fmtTime(DateTime d) {
    String two(int v) => v.toString().padLeft(2, '0');
    return '${d.month}/${d.day} ${two(d.hour)}:${two(d.minute)}';
  }

  void _showConversations() {
    if (_auth?.user != null) {
      unawaited(_store.syncFromServer());
    }
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return AnimatedBuilder(
          animation: _store,
          builder: (ctx, _) => StatefulBuilder(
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
                              _controller.cancelAllForClear();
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
                          final replying = _controller.isStreaming(c.id);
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
                                        Row(
                                          children: [
                                            Text(
                                              _fmtTime(c.updatedAt),
                                              style: IosText.caption1(
                                                  color: p.secondaryLabel),
                                            ),
                                            if (replying) ...[
                                              const SizedBox(width: 8),
                                              Text(
                                                '正在回复…',
                                                style: IosText.caption1(
                                                    color: p.accent),
                                              ),
                                            ],
                                          ],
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
                                      _controller
                                          .cancelForConversationDelete(c.id);
                                      await _store.delete(c.id);
                                      if (ctx.mounted) setSheet(() {});
                                      if (wasCurrent && mounted) {
                                        final next = _newConversation();
                                        _controller
                                            .setCurrentConversation(next);
                                        setState(() => _current = next);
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
          ),
        );
      },
    );
  }

  void _showModelSwitcher() {
    final manualModel = _custom.model.trim();
    final customModels = <String>[
      ..._baseModels.selectedCustomModels,
      if (manualModel.isNotEmpty &&
          !_baseModels.selectedCustomModels.contains(manualModel))
        manualModel,
    ];
    final hasCustomBase = _custom.isActive &&
        _custom.baseUrl.trim().isNotEmpty &&
        _custom.apiKey.trim().isNotEmpty;
    final allCustomActive = hasCustomBase &&
        BaseModelCatalog.isCustomModelId(_baseModels.assistantModelId);
    final activeCustomName = allCustomActive
        ? BaseModelCatalog.extractCustomModelName(_baseModels.assistantModelId)
        : '';
    final totalOptions = 1 + (hasCustomBase ? customModels.length : 0);
    var query = '';
    showCelstSheet<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setSheetState) {
            final q = query.trim().toLowerCase();
            final filteredCustom = hasCustomBase
                ? customModels
                    .where((m) => q.isEmpty || m.toLowerCase().contains(q))
                    .toList(growable: false)
                : const <String>[];
            final showSpark = q.isEmpty ||
                'spark-x2.6-4b'.contains(q) ||
                'spark'.contains(q);
            return ConstrainedBox(
              constraints: BoxConstraints(
                maxHeight: MediaQuery.sizeOf(ctx).height * 0.72,
              ),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Padding(
                      padding:
                          const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
                      child:
                          Text('切换模型', style: IosText.title3(color: p.label)),
                    ),
                    if (totalOptions > 3) ...[
                      TextField(
                        autocorrect: false,
                        style: IosText.subheadline(color: p.label),
                        decoration: celstGlassInputDecoration(
                          p,
                          hintText: '搜索模型名称',
                          prefixIcon: Icon(
                            Icons.search_rounded,
                            size: 18,
                            color: p.secondaryLabel,
                          ),
                        ),
                        onChanged: (v) => setSheetState(() => query = v),
                      ),
                      const SizedBox(height: IosSpacing.s12),
                    ],
                    Flexible(
                      child: SingleChildScrollView(
                        physics: const BouncingScrollPhysics(),
                        child: CelstGroupedList(
                          children: [
                            if (showSpark)
                              CelstGroupedRow(
                                icon: Icons.auto_awesome_rounded,
                                iconBg: p.indigo,
                                title: 'Spark-X2.6-4B',
                                subtitle:
                                    BaseModelCatalog.builtinModels.first.subtitle,
                                trailing: !allCustomActive
                                    ? Icon(
                                        Icons.check_circle_rounded,
                                        size: 22,
                                        color: p.accent,
                                      )
                                    : null,
                                onTap: () async {
                                  triggerIosHaptic(selection: true);
                                  final nextBase =
                                      _baseModels.selectAssistantModel(
                                    BaseModelCatalog.sparkId,
                                  );
                                  await nextBase.save();
                                  if (!mounted) return;
                                  setState(() => _baseModels = nextBase);
                                  if (ctx.mounted) Navigator.of(ctx).pop();
                                },
                              ),
                            for (final mid in filteredCustom)
                              CelstGroupedRow(
                                icon: Icons.bolt_rounded,
                                iconBg: p.teal,
                                title: mid,
                                subtitle:
                                    '自定义模型 · ${_custom.protocol.toUpperCase()}',
                                trailing:
                                    (allCustomActive && activeCustomName == mid)
                                        ? Icon(
                                            Icons.check_circle_rounded,
                                            size: 22,
                                            color: p.accent,
                                          )
                                        : null,
                                onTap: () async {
                                  triggerIosHaptic(selection: true);
                                  final cid =
                                      BaseModelCatalog.customModelId(mid);
                                  final nextBase =
                                      _baseModels.selectAssistantModel(cid);
                                  final updated = _custom.copyWith(
                                    enabled: true,
                                    model: mid,
                                  );
                                  await updated.save();
                                  await nextBase.save();
                                  if (!mounted) return;
                                  setState(() {
                                    _custom = updated;
                                    _baseModels = nextBase;
                                  });
                                  if (ctx.mounted) Navigator.of(ctx).pop();
                                },
                              ),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    );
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
      decoration: CelstShape.squircleDecoration(
        radius: size >= 40 ? IosRadius.sm : 10,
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
  final bool showAvatar;
  final bool isFirstInGroup;
  final bool isLastInGroup;
  final VoidCallback? onRetry;
  final ValueChanged<AssistantAttachment>? onOpenAttachment;

  const _MessageBubble({
    super.key,
    required this.message,
    required this.palette,
    required this.streaming,
    required this.reduceMotion,
    required this.maxBubbleWidth,
    this.showAvatar = true,
    this.isFirstInGroup = true,
    this.isLastInGroup = true,
    this.onRetry,
    this.onOpenAttachment,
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
            ? renderAssistantRichText(
                shown,
                baseStyle,
                p,
                onOpenUrl: (url, label) => unawaited(
                  openInAppBrowser(context, url, title: label),
                ),
                userBubble: true,
              )
            : renderAssistantRichText(
                shown,
                baseStyle,
                p,
                onOpenUrl: (url, label) => unawaited(
                  openInAppBrowser(context, url, title: label),
                ),
              ),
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
          topLeft: Radius.circular(
              isUser || isFirstInGroup ? IosRadius.md + 2 : IosRadius.sm),
          topRight: const Radius.circular(IosRadius.md + 2),
          bottomLeft: Radius.circular(
              isUser ? IosRadius.md + 2 : (isLastInGroup ? 6 : IosRadius.sm)),
          bottomRight: Radius.circular(isUser ? 6 : IosRadius.md + 2),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (message.attachments.isNotEmpty) ...[
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final att in message.attachments)
                  GestureDetector(
                    onTap: () => onOpenAttachment?.call(att),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      decoration: BoxDecoration(
                        color: isUser
                            ? Colors.white.withValues(alpha: 0.2)
                            : p.secondaryFill,
                        borderRadius: BorderRadius.circular(IosRadius.sm),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            att.isImage
                                ? Icons.image_rounded
                                : Icons.insert_drive_file_rounded,
                            size: 14,
                            color: isUser ? Colors.white : p.accent,
                          ),
                          const SizedBox(width: 5),
                          ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 160),
                            child: Text(
                              att.name,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.caption2(
                                color: isUser ? Colors.white : p.label,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 6),
          ],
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
        if (showAvatar)
          _AssistantAvatar(size: 30, palette: p)
        else
          const SizedBox(width: 30),
        const SizedBox(width: 10),
        Flexible(child: bubble),
      ],
    );
  }
}

final RegExp _inlineRe = RegExp(
  r'(\[[^\]\n]+\]\(https?://[^\s)]+\)|https?://[^\s<>()]+|\*\*[^*\n]+\*\*|`[^`\n]+`)',
);

/// Tiny markdown subset: links, `**bold**`, `` `code` ``, `- ` bullets and `#` headings.
TextSpan renderAssistantRichText(
  String text,
  TextStyle base,
  CelstPalette p, {
  void Function(String url, String label)? onOpenUrl,
  bool userBubble = false,
}) {
  final spans = <InlineSpan>[];
  final lines = text.split('\n');
  final linkColor = userBubble ? Colors.white : p.accent;
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i];
    var style = base;
    if (!userBubble) {
      final bullet = RegExp(r'^\s*[-*]\s+').firstMatch(line);
      if (bullet != null) {
        line = '•  ${line.substring(bullet.end)}';
      }
      final heading = RegExp(r'^#{1,6}\s+').firstMatch(line);
      if (heading != null) {
        line = line.substring(heading.end);
        style = base.copyWith(fontWeight: FontWeight.w700);
      }
    }
    var cursor = 0;
    for (final m in _inlineRe.allMatches(line)) {
      if (m.start > cursor) {
        spans.add(TextSpan(text: line.substring(cursor, m.start), style: style));
      }
      final tok = m.group(0)!;
      if (tok.startsWith('[') && tok.contains('](')) {
        final sep = tok.indexOf('](');
        final label = tok.substring(1, sep);
        final url = tok.substring(sep + 2, tok.length - 1);
        spans.add(TextSpan(
          text: label,
          style: style.copyWith(
            color: linkColor,
            decoration: TextDecoration.underline,
            decorationColor: linkColor,
          ),
          recognizer: onOpenUrl == null
              ? null
              : (TapGestureRecognizer()..onTap = () => onOpenUrl(url, label)),
        ));
      } else if (tok.startsWith('http://') || tok.startsWith('https://')) {
        spans.add(TextSpan(
          text: tok,
          style: style.copyWith(
            color: linkColor,
            decoration: TextDecoration.underline,
            decorationColor: linkColor,
          ),
          recognizer: onOpenUrl == null
              ? null
              : (TapGestureRecognizer()..onTap = () => onOpenUrl(tok, tok)),
        ));
      } else if (tok.startsWith('**')) {
        spans.add(TextSpan(
          text: tok.substring(2, tok.length - 2),
          style: style.copyWith(fontWeight: FontWeight.w700),
        ));
      } else {
        spans.add(TextSpan(
          text: tok.substring(1, tok.length - 1),
          style: style.copyWith(
            backgroundColor: p.tertiaryFill,
            color: userBubble ? Colors.white : p.accent,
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
