import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/widgets.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../auth/auth_controller.dart';
import '../fonts/glyph_guard.dart';
import '../history/exam_history_store.dart';
import 'assistant_attachment.dart';
import 'assistant_reply_parser.dart';
import 'assistant_service.dart';
import 'assistant_store.dart';

sealed class _RevealOp {
  const _RevealOp();
}

final class _RevealText extends _RevealOp {
  String text;
  _RevealText(this.text);
}

final class _RevealSplit extends _RevealOp {
  const _RevealSplit();
}

class _ActiveReplyTask {
  final String conversationId;
  final AssistantConversation conversation;
  final String groupId;
  String currentMessageId;
  final List<String> bubbleMessageIds;
  final List<AssistantMessage> historySnapshot;
  final String contextText;
  final AssistantCustomLlm? custom;
  final String? modelId;
  final List<String> attachmentIds;
  final List<String> inlineAttachments;
  final DateTime createdAt;

  final AssistantReplyStreamParser parser;
  final List<_RevealOp> queue = [];

  String? requestId;
  String? runId;
  int serverOffset = 0;
  bool serverOffsetSeen = false;
  bool streamDone = false;
  bool cancelled = false;
  bool fastCatchUp = false;
  String? terminalError;
  String? statusText;

  int pauseTicks = 0;
  int retryAttempts = 0;
  int sseConsecutiveFailures = 0;
  bool pollingInFlight = false;
  StreamSubscription<String>? sub;
  Timer? retryTimer;
  DateTime? lastChunkAt;
  DateTime? lastPersistAt;

  _ActiveReplyTask({
    required this.conversationId,
    required this.conversation,
    required this.groupId,
    required this.currentMessageId,
    required this.bubbleMessageIds,
    required this.historySnapshot,
    required this.contextText,
    required this.createdAt,
    this.custom,
    this.modelId,
    this.attachmentIds = const [],
    this.inlineAttachments = const [],
    this.requestId,
    this.runId,
    this.serverOffset = 0,
    this.serverOffsetSeen = false,
    AssistantReplyStreamParser? parser,
  }) : parser = parser ?? AssistantReplyStreamParser();

  bool get hasPendingWork => queue.isNotEmpty || pauseTicks > 0;
}

/// App-scoped background controller for Aure chat replies.
///
/// Decouples streaming, reconnection, persistence, and multi-bubble pacing
/// from `AssistantTabView` lifecycle so replies continue cleanly when the user
/// backgrounds the app, switches tabs/routes, or opens another conversation.
class AssistantChatController extends ChangeNotifier {
  static const String _inflightPrefix = 'assistant.inflight_runs.v1.';
  static const int _maxInflightAgeMs = 30 * 60 * 1000;
  static const List<int> _retryBackoffMs = [600, 1200, 2500, 4000, 5000];
  static const int _splitPauseTicks = 12; // ~360ms natural inter-message pause

  final AssistantStore store;
  AuthController? _authController;
  ExamHistoryStore? _historyStore;
  final AssistantService? serviceOverride;
  AssistantService? _ownedService;

  AssistantConversation? currentConversation;
  void Function(String conversationId, String fullText)? onReplyCompleted;

  final Map<String, _ActiveReplyTask> _tasks = {};
  Timer? _revealTimer;
  bool _appInBackground = false;
  DateTime? _pausedAt;
  bool _viewAttached = false;
  bool _reduceMotion = false;
  bool _disposed = false;
  String? _boundUserId;
  int _seq = 0;

  AssistantChatController({
    required this.store,
    AuthController? authController,
    ExamHistoryStore? historyStore,
    this.serviceOverride,
  })  : _authController = authController,
        _historyStore = historyStore;

  AuthController? get authController => _authController;
  ExamHistoryStore? get historyStore => _historyStore;

  void updateDependencies({
    AuthController? authController,
    ExamHistoryStore? historyStore,
  }) {
    if (_authController != authController) {
      _authController = authController;
      _ownedService = null;
    }
    _historyStore = historyStore;
  }

  AssistantService? get _service {
    if (serviceOverride != null) return serviceOverride;
    final auth = _authController;
    if (auth == null) return null;
    return _ownedService ??= AssistantService(auth);
  }

  bool get viewAttached => _viewAttached;
  bool get reduceMotion => _reduceMotion;
  set reduceMotion(bool value) {
    _reduceMotion = value;
  }

  bool get appInBackground => _appInBackground;
  int get activeRunCount => _tasks.length;
  Set<String> get activeConversationIds =>
      Set<String>.unmodifiable(_tasks.keys);

  bool isStreaming(String? conversationId) {
    if (conversationId == null || conversationId.isEmpty) return false;
    return _tasks.containsKey(conversationId);
  }

  bool get isCurrentStreaming => isStreaming(currentConversation?.id);

  String? statusTextFor(String? conversationId) {
    if (conversationId == null || conversationId.isEmpty) return null;
    return _tasks[conversationId]?.statusText;
  }

  String? get currentStatusText => statusTextFor(currentConversation?.id);

  void attachView() {
    _viewAttached = true;
    for (final task in _tasks.values) {
      if (task.queue.isNotEmpty) {
        task.fastCatchUp = true;
      }
    }
    if (_tasks.isNotEmpty) {
      _ensureRevealTimer();
    }
  }

  void detachView() {
    _viewAttached = false;
  }

  void setCurrentConversation(AssistantConversation? conv) {
    currentConversation = conv;
  }

  void _flushAndPersistInflightTasks() {
    for (final task in List<_ActiveReplyTask>.from(_tasks.values)) {
      if (_drainAllOps(task)) {
        task.lastPersistAt = DateTime.now();
        unawaited(store.save(task.conversation));
      } else {
        unawaited(store.save(task.conversation));
      }
    }
    unawaited(_persistInflightRuns());
  }

  void setAppLifecycleState(AppLifecycleState state) {
    if (_disposed) return;
    switch (state) {
      case AppLifecycleState.inactive:
        if (!_appInBackground) {
          _appInBackground = true;
          _pausedAt ??= DateTime.now();
          unawaited(_persistInflightRuns());
        }
        break;
      case AppLifecycleState.paused:
      case AppLifecycleState.hidden:
        if (!_appInBackground) {
          _appInBackground = true;
          _pausedAt ??= DateTime.now();
        }
        _flushAndPersistInflightTasks();
        break;
      case AppLifecycleState.detached:
        _appInBackground = true;
        _pausedAt ??= DateTime.now();
        _flushAndPersistInflightTasks();
        break;
      case AppLifecycleState.resumed:
        final wasBackgrounded = _appInBackground;
        final pausedAt = _pausedAt;
        _appInBackground = false;
        _pausedAt = null;
        if (!wasBackgrounded) return;
        final now = DateTime.now();
        final pausedDur =
            pausedAt == null ? Duration.zero : now.difference(pausedAt);
        for (final task in List<_ActiveReplyTask>.from(_tasks.values)) {
          if (task.cancelled || task.streamDone) continue;
          if (task.retryTimer != null) {
            task.retryTimer?.cancel();
            task.retryTimer = null;
            task.retryAttempts = 0;
            task.fastCatchUp = true;
            _reconnectTask(task);
            continue;
          }
          // Protect against half-open mobile TCP sockets after backgrounding.
          final staleSocket = task.runId != null &&
              pausedDur >= const Duration(seconds: 2) &&
              (task.lastChunkAt == null ||
                  now.difference(task.lastChunkAt!) >=
                      const Duration(seconds: 2));
          if (staleSocket) {
            task.sub?.cancel();
            task.sub = null;
            task.retryAttempts = 0;
            task.fastCatchUp = true;
            _reconnectTask(task);
          }
        }
        break;
    }
  }

  Future<void> bindUser(String userId) async {
    final next = userId.trim().isEmpty ? 'local' : userId.trim();
    await store.bindUser(next);
    if (_disposed) return;
    if (_boundUserId != next) {
      _boundUserId = next;
    }
    await _recoverPersistedInflightRuns(next);
  }

  Future<void> _recoverPersistedInflightRuns(String uid) async {
    if (_service == null) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString('$_inflightPrefix$uid');
      if (raw == null || raw.isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is! List) return;
      final nowMs = DateTime.now().millisecondsSinceEpoch;
      final kept = <Map<String, dynamic>>[];

      for (final item in decoded) {
        if (item is! Map) continue;
        final convId = item['conversation_id']?.toString().trim() ?? '';
        final runId = item['run_id']?.toString().trim() ?? '';
        final groupId = item['group_id']?.toString().trim() ?? '';
        final msgId = item['message_id']?.toString().trim() ?? '';
        final offset = (item['offset'] as num?)?.toInt() ?? 0;
        final ts = (item['ts'] as num?)?.toInt() ?? 0;
        if (convId.isEmpty || runId.isEmpty) continue;
        if (nowMs - ts > _maxInflightAgeMs) continue;
        if (_tasks.containsKey(convId)) {
          kept.add(Map<String, dynamic>.from(item));
          continue;
        }
        AssistantConversation? conv;
        for (final c in store.conversations) {
          if (c.id == convId) {
            conv = c;
            break;
          }
        }
        if (conv == null) continue;
        final recoveredGroup =
            groupId.isNotEmpty ? groupId : 'g${DateTime.now().microsecondsSinceEpoch}';
        final bubbleIds = <String>[];
        String activeMsgId = msgId;
        for (final m in conv.messages) {
          if (!m.isUser &&
              !m.isGreeting &&
              !m.isError &&
              m.groupId == recoveredGroup) {
            bubbleIds.add(m.id);
          }
        }
        if (bubbleIds.isEmpty) {
          if (activeMsgId.isEmpty ||
              !conv.messages.any((m) => m.id == activeMsgId)) {
            final placeholder = AssistantMessage(
              id: 'a${DateTime.now().microsecondsSinceEpoch}_${++_seq}',
              role: 'assistant',
              content: '',
              createdAt: DateTime.now(),
              groupId: recoveredGroup,
            );
            conv.messages.add(placeholder);
            activeMsgId = placeholder.id;
          }
          bubbleIds.add(activeMsgId);
        } else {
          activeMsgId = bubbleIds.last;
        }
        var nonEmptyCount = 0;
        for (final id in bubbleIds) {
          if (conv.messages.any(
            (m) => m.id == id && m.content.trim().isNotEmpty,
          )) {
            nonEmptyCount += 1;
          }
        }
        final task = _ActiveReplyTask(
          conversationId: convId,
          conversation: conv,
          groupId: recoveredGroup,
          currentMessageId: activeMsgId,
          bubbleMessageIds: bubbleIds,
          historySnapshot: const [],
          contextText: '',
          createdAt: DateTime.fromMillisecondsSinceEpoch(ts),
          runId: runId,
          serverOffset: math.max(0, offset),
          serverOffsetSeen: true,
          parser: AssistantReplyStreamParser(
            initialHasEmittedText: nonEmptyCount > 0,
            initialBubbleCount: nonEmptyCount,
          ),
        )..fastCatchUp = true;
        _tasks[convId] = task;
        kept.add(Map<String, dynamic>.from(item));
        _attachRunStream(task);
      }
      if (kept.isEmpty) {
        await prefs.remove('$_inflightPrefix$uid');
      } else {
        await prefs.setString('$_inflightPrefix$uid', jsonEncode(kept));
        _notifySafe();
      }
    } catch (_) {}
  }

  Future<void> _persistInflightRuns() async {
    final uid = _boundUserId ?? store.userId;
    if (uid.isEmpty) return;
    try {
      final prefs = await SharedPreferences.getInstance();
      final items = <Map<String, dynamic>>[];
      for (final task in _tasks.values) {
        if (task.cancelled || task.streamDone) continue;
        final rid = task.runId;
        if (rid == null || rid.isEmpty) continue;
        items.add({
          'conversation_id': task.conversationId,
          'run_id': rid,
          'group_id': task.groupId,
          'message_id': task.currentMessageId,
          'offset': task.serverOffset,
          'ts': task.createdAt.millisecondsSinceEpoch,
        });
      }
      if (items.isEmpty) {
        await prefs.remove('$_inflightPrefix$uid');
      } else {
        await prefs.setString('$_inflightPrefix$uid', jsonEncode(items));
      }
    } catch (_) {}
  }

  Future<void> sendMessage({
    required AssistantConversation conversation,
    required String text,
    List<AssistantAttachment> attachments = const [],
    AssistantCustomLlm? custom,
    String? modelId,
  }) async {
    final svc = _service;
    if (svc == null || _disposed || _tasks.containsKey(conversation.id)) return;
    final trimmed = text.trim();
    if (trimmed.isEmpty && attachments.isEmpty) return;

    final now = DateTime.now();
    final seq = ++_seq;
    final userMsg = AssistantMessage(
      id: 'u${now.microsecondsSinceEpoch}_$seq',
      role: 'user',
      content: trimmed.isNotEmpty ? trimmed : '请帮我分析这些附件',
      createdAt: now,
      attachments: attachments,
    );
    final groupId = 'g${now.microsecondsSinceEpoch}_$seq';
    final assistantPlaceholder = AssistantMessage(
      id: 'a${now.microsecondsSinceEpoch}_$seq',
      role: 'assistant',
      content: '',
      createdAt: now,
      groupId: groupId,
    );

    conversation.messages.add(userMsg);
    conversation.messages.add(assistantPlaceholder);

    final historySnapshot = List<AssistantMessage>.from(
      conversation.messages.sublist(0, conversation.messages.length - 1),
    );
    final ctx = buildAssistantContext(
      user: _authController?.user,
      history: _historyStore,
    );
    final reqId = 'req_${now.microsecondsSinceEpoch}_$seq';

    final task = _ActiveReplyTask(
      conversationId: conversation.id,
      conversation: conversation,
      groupId: groupId,
      currentMessageId: assistantPlaceholder.id,
      bubbleMessageIds: [assistantPlaceholder.id],
      historySnapshot: historySnapshot,
      contextText: ctx,
      createdAt: now,
      custom: custom,
      modelId: modelId,
      attachmentIds: [for (final a in attachments) if (!a.isLocalOnly) a.id],
      inlineAttachments: [
        for (final a in attachments)
          if (a.isLocalOnly &&
              a.localTextContext != null &&
              a.localTextContext!.isNotEmpty)
            a.localTextContext!,
      ],
      requestId: reqId,
    );
    _tasks[conversation.id] = task;

    unawaited(GlyphGuard.ensure(userMsg.content));
    unawaited(store.save(conversation));
    _notifySafe();
    _connectInitial(task);
  }

  void retryLastError({
    required AssistantConversation conversation,
    AssistantCustomLlm? custom,
    String? modelId,
  }) {
    final svc = _service;
    if (svc == null || _disposed || _tasks.containsKey(conversation.id)) return;
    if (conversation.messages.isEmpty || !conversation.messages.last.isError) {
      return;
    }

    final now = DateTime.now();
    final seq = ++_seq;
    conversation.messages.removeLast();
    final groupId = 'g${now.microsecondsSinceEpoch}_$seq';
    final placeholder = AssistantMessage(
      id: 'a${now.microsecondsSinceEpoch}_$seq',
      role: 'assistant',
      content: '',
      createdAt: now,
      groupId: groupId,
    );
    conversation.messages.add(placeholder);

    final historySnapshot = List<AssistantMessage>.from(
      conversation.messages.sublist(0, conversation.messages.length - 1),
    );
    List<AssistantAttachment> lastUserAttachments = const [];
    for (var i = historySnapshot.length - 1; i >= 0; i--) {
      if (historySnapshot[i].isUser) {
        lastUserAttachments = historySnapshot[i].attachments;
        break;
      }
    }
    final ctx = buildAssistantContext(
      user: _authController?.user,
      history: _historyStore,
    );
    final task = _ActiveReplyTask(
      conversationId: conversation.id,
      conversation: conversation,
      groupId: groupId,
      currentMessageId: placeholder.id,
      bubbleMessageIds: [placeholder.id],
      historySnapshot: historySnapshot,
      contextText: ctx,
      createdAt: now,
      custom: custom,
      modelId: modelId,
      attachmentIds: [
        for (final a in lastUserAttachments)
          if (!a.isLocalOnly) a.id,
      ],
      inlineAttachments: [
        for (final a in lastUserAttachments)
          if (a.isLocalOnly &&
              a.localTextContext != null &&
              a.localTextContext!.isNotEmpty)
            a.localTextContext!,
      ],
      requestId: 'req_${now.microsecondsSinceEpoch}_$seq',
    );
    _tasks[conversation.id] = task;
    _notifySafe();
    _connectInitial(task);
  }

  void _connectInitial(_ActiveReplyTask task) {
    final svc = _service;
    if (svc == null || task.cancelled || _disposed) return;
    task.sub?.cancel();
    task.retryTimer?.cancel();
    task.retryTimer = null;

    task.sub = svc
        .streamChat(
          history: task.historySnapshot,
          context: task.contextText,
          custom: task.custom,
          modelId: task.modelId,
          attachmentIds: task.attachmentIds,
          inlineAttachments: task.inlineAttachments,
          requestId: task.requestId,
          onRunId: (rid) {
            if (task.cancelled || _disposed) return;
            final changed = task.runId != rid;
            task.runId = rid;
            if (changed) {
              unawaited(_persistInflightRuns());
            }
          },
          onOffset: (off) {
            task.serverOffsetSeen = true;
            if (off > task.serverOffset) {
              task.serverOffset = off;
            }
          },
          onStatus: (st) {
            if (task.cancelled || _disposed) return;
            task.statusText = st;
            _notifySafe();
          },
          onDoneEvent: () {
            task.streamDone = true;
          },
        )
        .listen(
      (delta) => _onDelta(task, delta),
      onError: (Object err) => _onStreamError(task, err),
      onDone: () => _onStreamDone(task),
      cancelOnError: true,
    );
  }

  void _attachRunStream(_ActiveReplyTask task) {
    final svc = _service;
    final rid = task.runId;
    if (svc == null || rid == null || rid.isEmpty || task.cancelled || _disposed) {
      return;
    }
    task.sub?.cancel();
    task.retryTimer?.cancel();
    task.retryTimer = null;

    task.sub = svc
        .resumeRunStream(
          runId: rid,
          offset: task.serverOffset,
          onOffset: (off) {
            task.serverOffsetSeen = true;
            if (off > task.serverOffset) {
              task.serverOffset = off;
            }
          },
          onStatus: (st) {
            if (task.cancelled || _disposed) return;
            task.statusText = st;
            _notifySafe();
          },
          onDoneEvent: () {
            task.streamDone = true;
          },
        )
        .listen(
      (delta) => _onDelta(task, delta),
      onError: (Object err) => _onStreamError(task, err),
      onDone: () => _onStreamDone(task),
      cancelOnError: true,
    );
  }

  void _reconnectTask(_ActiveReplyTask task) {
    if (task.cancelled || task.streamDone || _disposed) return;
    if (task.runId != null && task.runId!.isNotEmpty) {
      if (task.sseConsecutiveFailures >= 2) {
        unawaited(_pollTask(task));
      } else {
        _attachRunStream(task);
      }
      return;
    }
    if (task.serverOffset == 0 && task.requestId != null) {
      _connectInitial(task);
    }
  }

  Future<void> _pollTask(_ActiveReplyTask task) async {
    final svc = _service;
    final rid = task.runId;
    if (svc == null ||
        rid == null ||
        rid.isEmpty ||
        task.pollingInFlight ||
        task.cancelled ||
        _disposed) {
      return;
    }
    task.pollingInFlight = true;
    try {
      final snap = await svc.pollRun(runId: rid, offset: task.serverOffset);
      if (task.cancelled || _disposed) return;
      task.sseConsecutiveFailures = 0;
      task.retryAttempts = 0;
      task.serverOffsetSeen = true;
      if (snap.delta.isNotEmpty) {
        _onDelta(task, snap.delta, serverOffsetAlreadyUpdated: true);
      }
      if (snap.offset > task.serverOffset) {
        task.serverOffset = snap.offset;
      }
      if (snap.done) {
        if (snap.status == 'failed') {
          task.terminalError = snap.error ?? '助手回复中断，请重试';
        }
        task.streamDone = true;
        _enqueueEvents(task, task.parser.flush());
        _ensureRevealTimer();
        if (!task.hasPendingWork) {
          _finishTask(task);
        }
        return;
      }
      // Run is still in progress: continue catching up via SSE or poll backoff.
      _scheduleRetry(task, immediateRetryAfterPoll: true);
    } on AssistantException catch (e) {
      if (!e.recoverable) {
        _failTask(task, e.message);
      } else {
        _scheduleRetry(task);
      }
    } catch (_) {
      _scheduleRetry(task);
    } finally {
      task.pollingInFlight = false;
    }
  }

  void _onDelta(
    _ActiveReplyTask task,
    String delta, {
    bool serverOffsetAlreadyUpdated = false,
  }) {
    if (task.cancelled || _disposed || delta.isEmpty) return;
    task.lastChunkAt = DateTime.now();
    task.retryAttempts = 0;
    task.sseConsecutiveFailures = 0;
    if (!serverOffsetAlreadyUpdated && !task.serverOffsetSeen) {
      task.serverOffset += delta.runes.length;
    }
    if (task.statusText != null) {
      task.statusText = null;
      _notifySafe();
    }
    unawaited(GlyphGuard.ensure(delta));
    _enqueueEvents(task, task.parser.feed(delta));
    _ensureRevealTimer();
  }

  void _onStreamError(_ActiveReplyTask task, Object err) {
    if (task.cancelled || _disposed) return;
    final ex = err is AssistantException
        ? err
        : AssistantException(err.toString().isNotEmpty ? '网络异常，请重试' : '网络异常，请重试');
    if (ex.recoverable) {
      if (task.runId != null && task.runId!.isNotEmpty) {
        task.sseConsecutiveFailures += 1;
        task.statusText = _appInBackground ? null : '正在重连…';
        _notifySafe();
        _scheduleRetry(task);
        return;
      }
      if (task.serverOffset == 0 && task.requestId != null) {
        if (_appInBackground) {
          // Wait quietly until app resumes to retry idempotent request.
          task.retryTimer?.cancel();
          task.retryTimer = Timer(const Duration(seconds: 60), () {
            if (!task.cancelled && !_disposed && _appInBackground) {
              return;
            }
            _reconnectTask(task);
          });
          return;
        }
        if (task.retryAttempts < 2) {
          _scheduleRetry(task);
          return;
        }
      }
    }
    _failTask(task, ex.message);
  }

  void _onStreamDone(_ActiveReplyTask task) {
    if (task.cancelled || _disposed) return;
    if (task.streamDone || task.runId == null || task.runId!.isEmpty) {
      task.streamDone = true;
      _enqueueEvents(task, task.parser.flush());
      _ensureRevealTimer();
      if (!task.hasPendingWork) {
        _finishTask(task);
      }
      return;
    }
    // Stream closed before an explicit done/error event while we have a runId.
    task.sseConsecutiveFailures += 1;
    _scheduleRetry(task);
  }

  void _scheduleRetry(
    _ActiveReplyTask task, {
    bool immediateRetryAfterPoll = false,
  }) {
    if (task.cancelled || task.streamDone || _disposed) return;
    task.retryTimer?.cancel();
    final idx = math.min(task.retryAttempts, _retryBackoffMs.length - 1);
    final delayMs = immediateRetryAfterPoll ? 1200 : _retryBackoffMs[idx];
    if (!_appInBackground) {
      task.retryAttempts += 1;
    }
    task.retryTimer = Timer(Duration(milliseconds: delayMs), () {
      task.retryTimer = null;
      _reconnectTask(task);
    });
  }

  void _failTask(_ActiveReplyTask task, String message) {
    task.terminalError = message;
    task.streamDone = true;
    task.statusText = null;
    _enqueueEvents(task, task.parser.flush());
    _ensureRevealTimer();
    if (!task.hasPendingWork) {
      _finishTask(task);
    }
  }

  void _enqueueEvents(_ActiveReplyTask task, List<AssistantReplyEvent> events) {
    for (final ev in events) {
      if (ev is AssistantReplySplit) {
        task.queue.add(const _RevealSplit());
      } else if (ev is AssistantReplyText && ev.text.isNotEmpty) {
        if (task.queue.isNotEmpty && task.queue.last is _RevealText) {
          (task.queue.last as _RevealText).text += ev.text;
        } else {
          task.queue.add(_RevealText(ev.text));
        }
      }
    }
  }

  void _ensureRevealTimer() {
    if (_revealTimer != null || _disposed) return;
    _revealTimer = Timer.periodic(
      const Duration(milliseconds: 30),
      (_) => _tickAll(),
    );
  }

  void _tickAll() {
    if (_disposed || _tasks.isEmpty) {
      _revealTimer?.cancel();
      _revealTimer = null;
      return;
    }

    var changed = false;
    final toFinish = <_ActiveReplyTask>[];

    for (final task in List<_ActiveReplyTask>.from(_tasks.values)) {
      if (task.cancelled) continue;
      final instant = !_viewAttached || _reduceMotion || task.fastCatchUp;

      if (instant) {
        if (_drainAllOps(task)) {
          changed = true;
        }
        task.pauseTicks = 0;
        if (_viewAttached && !_reduceMotion && task.fastCatchUp) {
          task.fastCatchUp = false;
        }
        if (task.streamDone) {
          toFinish.add(task);
        }
      } else {
        if (task.pauseTicks > 0) {
          task.pauseTicks -= 1;
          continue;
        }
        if (task.queue.isEmpty) {
          if (task.streamDone) {
            toFinish.add(task);
          }
          continue;
        }
        final head = task.queue.first;
        if (head is _RevealSplit) {
          task.queue.removeAt(0);
          if (_applySplitOp(task)) {
            changed = true;
            task.pauseTicks = _splitPauseTicks;
          }
          continue;
        }
        if (head is _RevealText) {
          final pendingLen = head.text.length;
          var n = math.max(1, (pendingLen / 10).ceil());
          n = math.min(n, pendingLen);
          if (n < pendingLen) {
            final unit = head.text.codeUnitAt(n - 1);
            if (unit >= 0xD800 && unit <= 0xDBFF) n += 1;
          }
          final piece = head.text.substring(0, n);
          if (n >= pendingLen) {
            task.queue.removeAt(0);
          } else {
            head.text = head.text.substring(n);
          }
          _appendToCurrentBubble(task, piece);
          changed = true;
        }
        if (task.queue.isEmpty && task.streamDone) {
          toFinish.add(task);
        }
      }

      if (changed && !task.streamDone) {
        final now = DateTime.now();
        if (task.lastPersistAt == null ||
            now.difference(task.lastPersistAt!) >= const Duration(seconds: 2)) {
          task.lastPersistAt = now;
          unawaited(store.save(task.conversation));
          unawaited(_persistInflightRuns());
        }
      }
    }

    if (changed) {
      _notifySafe();
    }
    for (final task in toFinish) {
      _finishTask(task);
    }
    if (_tasks.isEmpty) {
      _revealTimer?.cancel();
      _revealTimer = null;
    }
  }

  bool _drainAllOps(_ActiveReplyTask task) {
    var changed = false;
    while (task.queue.isNotEmpty) {
      final op = task.queue.removeAt(0);
      if (op is _RevealSplit) {
        if (_applySplitOp(task)) changed = true;
      } else if (op is _RevealText && op.text.isNotEmpty) {
        _appendToCurrentBubble(task, op.text);
        changed = true;
      }
    }
    return changed;
  }

  int _findMessageIndex(AssistantConversation conv, String messageId) {
    for (var i = conv.messages.length - 1; i >= 0; i--) {
      if (conv.messages[i].id == messageId) return i;
    }
    return -1;
  }

  void _appendToCurrentBubble(_ActiveReplyTask task, String piece) {
    final conv = task.conversation;
    final idx = _findMessageIndex(conv, task.currentMessageId);
    if (idx < 0) return;
    final msg = conv.messages[idx];
    conv.messages[idx] = msg.copyWith(content: msg.content + piece);
  }

  bool _applySplitOp(_ActiveReplyTask task) {
    final conv = task.conversation;
    final idx = _findMessageIndex(conv, task.currentMessageId);
    if (idx >= 0) {
      final cur = conv.messages[idx];
      if (cur.content.trim().isEmpty) {
        return false;
      }
      conv.messages[idx] = cur.copyWith(content: cur.content.trimRight());
    }
    final nextId =
        'a${DateTime.now().microsecondsSinceEpoch}_${++_seq}_${task.bubbleMessageIds.length}';
    final nextMsg = AssistantMessage(
      id: nextId,
      role: 'assistant',
      content: '',
      createdAt: DateTime.now(),
      groupId: task.groupId,
    );
    var insertAt = conv.messages.length;
    if (idx >= 0) {
      insertAt = idx + 1;
    }
    conv.messages.insert(insertAt, nextMsg);
    task.currentMessageId = nextId;
    task.bubbleMessageIds.add(nextId);
    return true;
  }

  void _finishTask(_ActiveReplyTask task) {
    if (task.cancelled || !_tasks.containsKey(task.conversationId)) return;
    _enqueueEvents(task, task.parser.flush());
    _drainAllOps(task);
    task.sub?.cancel();
    task.sub = null;
    task.retryTimer?.cancel();
    task.retryTimer = null;
    task.statusText = null;
    _tasks.remove(task.conversationId);

    final conv = task.conversation;
    // Drop any trailing empty bubble when earlier bubbles already have content.
    while (task.bubbleMessageIds.length > 1) {
      final lastId = task.bubbleMessageIds.last;
      final idx = _findMessageIndex(conv, lastId);
      if (idx >= 0 && conv.messages[idx].content.trim().isEmpty) {
        conv.messages.removeAt(idx);
        task.bubbleMessageIds.removeLast();
        task.currentMessageId = task.bubbleMessageIds.last;
      } else {
        break;
      }
    }

    // Trim whitespace on every bubble in this turn.
    final parts = <String>[];
    for (final bid in task.bubbleMessageIds) {
      final idx = _findMessageIndex(conv, bid);
      if (idx >= 0) {
        final trimmed = conv.messages[idx].content.trim();
        conv.messages[idx] = conv.messages[idx].copyWith(content: trimmed);
        if (trimmed.isNotEmpty) parts.add(trimmed);
      }
    }

    final err = task.terminalError;
    final lastId = task.bubbleMessageIds.last;
    final lastIdx = _findMessageIndex(conv, lastId);
    String? completedFullText;

    if (err != null) {
      if (parts.isEmpty) {
        if (lastIdx >= 0) {
          conv.messages[lastIdx] = conv.messages[lastIdx].copyWith(
            content: err,
            isError: true,
          );
        }
      } else if (lastIdx >= 0) {
        conv.messages[lastIdx] = conv.messages[lastIdx].copyWith(
          content: '${conv.messages[lastIdx].content}\n\n（已中断：$err）',
        );
      }
    } else if (parts.isEmpty) {
      if (lastIdx >= 0) {
        conv.messages[lastIdx] = conv.messages[lastIdx].copyWith(
          content: '我这边暂时没想好怎么回答，换个说法再问问我吧。',
          isError: true,
        );
      }
    } else {
      completedFullText = parts.join('\n\n');
    }

    final glyphText = completedFullText ??
        (lastIdx >= 0 ? conv.messages[lastIdx].content : '');
    if (glyphText.isNotEmpty) {
      unawaited(GlyphGuard.ensure(glyphText).then((_) {
        _notifySafe();
      }));
    }

    unawaited(store.save(conv));
    unawaited(_persistInflightRuns());
    _notifySafe();

    if (completedFullText != null && _viewAttached) {
      onReplyCompleted?.call(task.conversationId, completedFullText);
    }
  }

  /// Explicitly stops a running reply (Stop button). Returns restored user prompt
  /// text if no assistant characters had arrived yet.
  String? stopConversation(String conversationId) {
    final task = _tasks.remove(conversationId);
    if (task == null) return null;
    task.cancelled = true;
    task.sub?.cancel();
    task.sub = null;
    task.retryTimer?.cancel();
    task.retryTimer = null;
    task.statusText = null;
    if (task.runId != null && task.runId!.isNotEmpty) {
      unawaited(_service?.cancelRun(task.runId!));
    }

    _enqueueEvents(task, task.parser.flush());
    _drainAllOps(task);

    final conv = task.conversation;
    var hasContent = false;
    for (final bid in List<String>.from(task.bubbleMessageIds)) {
      final idx = _findMessageIndex(conv, bid);
      if (idx < 0) continue;
      final t = conv.messages[idx].content.trim();
      if (t.isEmpty) {
        conv.messages.removeAt(idx);
        task.bubbleMessageIds.remove(bid);
      } else {
        conv.messages[idx] = conv.messages[idx].copyWith(content: t);
        hasContent = true;
      }
    }

    String? restoredPrompt;
    if (!hasContent &&
        conv.messages.isNotEmpty &&
        conv.messages.last.isUser) {
      restoredPrompt = conv.messages.last.content;
      conv.messages.removeLast();
    }

    if (_tasks.isEmpty) {
      _revealTimer?.cancel();
      _revealTimer = null;
    }
    unawaited(store.save(conv));
    unawaited(_persistInflightRuns());
    _notifySafe();
    return restoredPrompt;
  }

  void cancelForConversationDelete(String conversationId) {
    final task = _tasks.remove(conversationId);
    if (task == null) return;
    task.cancelled = true;
    task.sub?.cancel();
    task.retryTimer?.cancel();
    if (task.runId != null && task.runId!.isNotEmpty) {
      unawaited(_service?.cancelRun(task.runId!));
    }
    if (_tasks.isEmpty) {
      _revealTimer?.cancel();
      _revealTimer = null;
    }
    unawaited(_persistInflightRuns());
    _notifySafe();
  }

  void cancelAllForClear() {
    for (final task in List<_ActiveReplyTask>.from(_tasks.values)) {
      task.cancelled = true;
      task.sub?.cancel();
      task.retryTimer?.cancel();
      if (task.runId != null && task.runId!.isNotEmpty) {
        unawaited(_service?.cancelRun(task.runId!));
      }
    }
    _tasks.clear();
    _revealTimer?.cancel();
    _revealTimer = null;
    unawaited(_persistInflightRuns());
    _notifySafe();
  }

  void stopAllForLogout() {
    for (final task in _tasks.values) {
      task.cancelled = true;
      task.sub?.cancel();
      task.retryTimer?.cancel();
    }
    _tasks.clear();
    _revealTimer?.cancel();
    _revealTimer = null;
    _boundUserId = null;
    currentConversation = null;
    _notifySafe();
  }

  void _notifySafe() {
    if (!_disposed) {
      notifyListeners();
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _revealTimer?.cancel();
    for (final task in _tasks.values) {
      task.cancelled = true;
      task.sub?.cancel();
      task.retryTimer?.cancel();
    }
    _tasks.clear();
    super.dispose();
  }
}
