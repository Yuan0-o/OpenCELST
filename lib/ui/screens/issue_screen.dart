import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// 应用内「问题反馈」页（原 issue.opencelst.cv 已迁入 app.opencelst.cv/issue 与 App）。
/// 登录后直接按账号隔离工单，无需查看密钥。
class IssueScreen extends StatefulWidget {
  final AuthController authController;
  final String? initialTicket;

  const IssueScreen({
    super.key,
    required this.authController,
    this.initialTicket,
  });

  @override
  State<IssueScreen> createState() => _IssueScreenState();
}

enum _IssueTab { list, create }

class _IssueScreenState extends State<IssueScreen> {
  static const List<(String, String)> _categories = [
    ('bug', 'Bug'),
    ('paper', '题目纠错'),
    ('feature', '功能建议'),
    ('other', '其他'),
  ];

  _IssueTab _tab = _IssueTab.list;
  bool _loadingList = true;
  String? _listError;
  List<FeedbackTicketSummary> _items = const [];

  String _category = 'bug';
  final TextEditingController _titleCtrl = TextEditingController();
  final TextEditingController _paperCtrl = TextEditingController();
  final TextEditingController _bodyCtrl = TextEditingController();
  bool _submitting = false;
  String? _formError;

  @override
  void initState() {
    super.initState();
    _loadList();
    final t = widget.initialTicket?.trim() ?? '';
    if (t.isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        _openThread(t);
      });
    }
  }

  @override
  void dispose() {
    _titleCtrl.dispose();
    _paperCtrl.dispose();
    _bodyCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadList() async {
    setState(() {
      _loadingList = true;
      _listError = null;
    });
    try {
      final list = await widget.authController.listIssues();
      if (!mounted) return;
      setState(() {
        _items = list;
        _loadingList = false;
      });
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _listError = e.message;
        _loadingList = false;
      });
    }
  }

  String _deviceSummary() {
    if (kIsWeb) return 'Web 浏览器';
    return switch (defaultTargetPlatform) {
      TargetPlatform.android => 'Android 客户端',
      TargetPlatform.iOS => 'iOS 客户端',
      TargetPlatform.windows => 'Windows 客户端',
      TargetPlatform.macOS => 'macOS 客户端',
      TargetPlatform.linux => 'Linux 客户端',
      TargetPlatform.fuchsia => 'Fuchsia 客户端',
    };
  }

  Future<void> _submitIssue() async {
    final title = _titleCtrl.text.trim();
    final body = _bodyCtrl.text.trim();
    if (title.length < 4) {
      setState(() => _formError = '标题至少 4 个字');
      return;
    }
    if (body.length < 10) {
      setState(() => _formError = '描述至少 10 个字');
      return;
    }
    setState(() {
      _submitting = true;
      _formError = null;
    });
    try {
      final ticket = await widget.authController.createIssue(
        category: _category,
        title: title,
        body: body,
        paper: _category == 'paper' ? _paperCtrl.text.trim() : '',
        device: _deviceSummary(),
      );
      if (!mounted) return;
      _titleCtrl.clear();
      _paperCtrl.clear();
      _bodyCtrl.clear();
      setState(() {
        _submitting = false;
        _tab = _IssueTab.list;
      });
      await _loadList();
      if (mounted && ticket.isNotEmpty) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('已提交，工单号：$ticket')),
        );
        _openThread(ticket);
      }
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _formError = e.message;
      });
    }
  }

  void _openThread(String ticket) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => _IssueThreadScreen(
          authController: widget.authController,
          ticket: ticket,
        ),
      ),
    ).then((_) {
      if (mounted) _loadList();
    });
  }

  Color _statusColor(CelstPalette p, String status) => switch (status) {
        'replied' || 'resolved' => p.green,
        'open' => p.orange,
        'not_planned' => p.secondaryLabel,
        _ => p.accent,
      };

  String _statusLabel(String status) => switch (status) {
        'replied' => '已回复',
        'resolved' => '已解决',
        'open' => '处理中',
        'not_planned' => '不予处理',
        _ => '已收到',
      };

  Future<void> _exportAllIssues() async {
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      final threads = await widget.authController.exportIssues();
      if (threads.isEmpty) {
        messenger?.showSnackBar(const SnackBar(content: Text('暂无可输出的工单')));
        return;
      }
      final buf = StringBuffer();
      for (final t in threads) {
        buf.writeln('【${t.categoryLabel}】${t.title} (${t.ticket})');
        buf.writeln('状态：${_statusLabel(t.status)}  创建时间：${t.createdAt}');
        for (final m in t.messages) {
          final who = m.role == 'maintainer' ? '官方' : '我';
          buf.writeln('  [$who] ${m.text}');
        }
        buf.writeln('---');
      }
      await Clipboard.setData(ClipboardData(text: buf.toString().trim()));
      messenger?.showSnackBar(
        SnackBar(content: Text('已输出 ${threads.length} 条工单并复制到剪贴板')),
      );
    } on AuthApiException catch (e) {
      messenger?.showSnackBar(SnackBar(content: Text(e.message)));
    } catch (_) {
      messenger?.showSnackBar(const SnackBar(content: Text('输出工单失败，请稍后重试')));
    }
  }

  Future<void> _confirmDeleteIssue(FeedbackTicketSummary item) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('删除工单？', style: IosText.headline(color: p.label)),
          content: Text(
            '确认删除工单「${item.title}」（${item.ticket}）？删除后无法恢复。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('删除'),
              isDestructive: true,
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (ok != true || !mounted) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      await widget.authController.deleteIssue(item.ticket);
      await _loadList();
      messenger?.showSnackBar(
        SnackBar(content: Text('已删除工单：${item.ticket}')),
      );
    } on AuthApiException catch (e) {
      messenger?.showSnackBar(SnackBar(content: Text(e.message)));
    } catch (_) {
      messenger?.showSnackBar(const SnackBar(content: Text('删除工单失败，请稍后重试')));
    }
  }

  Future<void> _confirmClearIssues() async {
    if (_tab == _IssueTab.create) {
      setState(() {
        _titleCtrl.clear();
        _paperCtrl.clear();
        _bodyCtrl.clear();
        _formError = null;
      });
      return;
    }
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('清空全部工单？', style: IosText.headline(color: p.label)),
          content: Text(
            '确认清空当前账号下的所有本地工单记录？清空后无法恢复。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('清空'),
              isDestructive: true,
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (ok != true || !mounted) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      final deleted = await widget.authController.clearIssues();
      await _loadList();
      messenger?.showSnackBar(
        SnackBar(content: Text('已清空 $deleted 条工单')),
      );
    } on AuthApiException catch (e) {
      messenger?.showSnackBar(SnackBar(content: Text(e.message)));
    } catch (_) {
      messenger?.showSnackBar(const SnackBar(content: Text('清空工单失败，请稍后重试')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Scaffold(
      backgroundColor: p.canvasBg,
      appBar: AppBar(
        backgroundColor: p.chromeBg,
        elevation: 0,
        scrolledUnderElevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_ios_new, size: 18),
          color: p.accent,
          onPressed: () => Navigator.of(context).pop(),
        ),
        title: Text('问题反馈', style: IosText.headline(color: p.label)),
        centerTitle: true,
        actions: [
          if (_tab == _IssueTab.list) ...[
            IconButton(
              icon: Icon(Icons.ios_share_rounded, size: 20, color: p.accent),
              onPressed: _exportAllIssues,
              tooltip: '输出',
            ),
            IconButton(
              icon: Icon(Icons.delete_sweep_outlined, size: 21, color: p.red),
              onPressed: _confirmClearIssues,
              tooltip: '清空',
            ),
            IconButton(
              icon: Icon(Icons.refresh_rounded, color: p.accent),
              onPressed: _loadList,
              tooltip: '刷新',
            ),
          ] else
            IconButton(
              icon: Icon(Icons.cleaning_services_outlined, size: 20, color: p.secondaryLabel),
              onPressed: _confirmClearIssues,
              tooltip: '清空',
            ),
        ],
      ),
      body: SafeArea(
        top: false,
        child: Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 720),
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
                  child: CelstSegmentedControl<_IssueTab>(
                    value: _tab,
                    onChanged: (v) => setState(() => _tab = v),
                    segments: const [
                      CelstSegment(value: _IssueTab.list, label: '我的工单'),
                      CelstSegment(value: _IssueTab.create, label: '提交反馈'),
                    ],
                  ),
                ),
                Expanded(
                  child: _tab == _IssueTab.list
                      ? _buildListView(p)
                      : _buildCreateView(p),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildListView(CelstPalette p) {
    if (_loadingList) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_listError != null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(_listError!, style: IosText.footnote(color: p.red)),
              const SizedBox(height: 12),
              GlassButton(
                variant: GlassButtonVariant.glass,
                onPressed: _loadList,
                child: const Text('重试'),
              ),
            ],
          ),
        ),
      );
    }
    if (_items.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.forum_outlined, size: 42, color: p.tertiaryLabel),
              const SizedBox(height: 12),
              Text('还没有提交过反馈', style: IosText.subheadline(color: p.secondaryLabel)),
              const SizedBox(height: 14),
              GlassButton(
                variant: GlassButtonVariant.filled,
                onPressed: () => setState(() => _tab = _IssueTab.create),
                child: const Text('提交第一条反馈'),
              ),
            ],
          ),
        ),
      );
    }
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 28),
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(4, 0, 0, 6),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  '共 ${_items.length} 条工单（仅本人与开发者可见）',
                  style: IosText.footnote(color: p.secondaryLabel),
                ),
              ),
              TextButton.icon(
                onPressed: _confirmClearIssues,
                style: TextButton.styleFrom(
                  foregroundColor: p.red,
                  minimumSize: const Size(44, 36),
                  padding: const EdgeInsets.symmetric(horizontal: 10),
                ),
                icon: Icon(Icons.delete_sweep_rounded, size: 17, color: p.red),
                label: CelstOpticalText(
                  '清空全部',
                  style: IosText.footnote(color: p.red)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
        ),
        CelstGroupedList(
          children: _items.map((item) {
            final sc = _statusColor(p, item.status);
            return Dismissible(
              key: ValueKey('issue-item-${item.ticket}'),
              direction: DismissDirection.endToStart,
              background: Container(
                alignment: Alignment.centerRight,
                padding: const EdgeInsets.only(right: 20),
                color: p.red,
                child: const Icon(
                  Icons.delete_outline_rounded,
                  color: Colors.white,
                  size: 22,
                ),
              ),
              confirmDismiss: (_) async {
                await _confirmDeleteIssue(item);
                return false;
              },
              child: CelstGroupedRow(
                title: item.title,
                subtitle: '${item.ticket} · ${item.categoryLabel}',
                onTap: () => _openThread(item.ticket),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    CelstPillBadge(
                      label: _statusLabel(item.status),
                      color: sc,
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                      tabular: false,
                    ),
                    const SizedBox(width: 2),
                    IconButton(
                      icon: Icon(Icons.delete_outline_rounded, size: 19, color: p.red),
                      tooltip: '删除工单',
                      constraints: const BoxConstraints(minWidth: 36, minHeight: 36),
                      padding: EdgeInsets.zero,
                      onPressed: () => _confirmDeleteIssue(item),
                    ),
                    Icon(Icons.chevron_right_rounded, color: p.tertiaryLabel, size: 20),
                  ],
                ),
              ),
            );
          }).toList(),
        ),
      ],
    );
  }

  Widget _buildCreateView(CelstPalette p) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 32),
      children: [
        GlassSurface(
          material: GlassMaterial.regular,
          backdrop: false,
          sheen: false,
          elevated: false,
          shape: CelstShape.squircle(
            IosRadius.lg,
            side: BorderSide(color: p.borderSubtle, width: 0.6),
          ),
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('分类', style: IosText.caption1(color: p.secondaryLabel)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: _categories.map((entry) {
                  final selected = _category == entry.$1;
                  return ChoiceChip(
                    label: CelstOpticalText(
                      entry.$2,
                      style: IosText.footnote(
                        color: selected ? Colors.white : p.label,
                      ).copyWith(fontWeight: FontWeight.w600),
                    ),
                    labelPadding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 5,
                    ),
                    padding: EdgeInsets.zero,
                    visualDensity: const VisualDensity(vertical: -1),
                    selected: selected,
                    onSelected: (_) => setState(() => _category = entry.$1),
                  );
                }).toList(),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: _titleCtrl,
                maxLength: 80,
                style: IosText.subheadline(color: p.label),
                decoration: const InputDecoration(
                  labelText: '标题（4–80 字）',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_category == 'paper') ...[
                const SizedBox(height: 12),
                TextField(
                  controller: _paperCtrl,
                  maxLength: 40,
                  style: IosText.subheadline(color: p.label),
                  decoration: const InputDecoration(
                    labelText: '卷号或题目位置（可选）',
                    border: OutlineInputBorder(),
                  ),
                ),
              ],
              const SizedBox(height: 12),
              TextField(
                controller: _bodyCtrl,
                maxLines: 6,
                maxLength: 5000,
                style: IosText.subheadline(color: p.label),
                decoration: const InputDecoration(
                  labelText: '详细描述（10–5000 字）',
                  alignLabelWithHint: true,
                  border: OutlineInputBorder(),
                ),
              ),
              if (_formError != null) ...[
                const SizedBox(height: 8),
                Text(_formError!, style: IosText.caption1(color: p.red)),
              ],
              const SizedBox(height: 14),
              SizedBox(
                height: 48,
                child: GlassButton(
                  variant: GlassButtonVariant.filled,
                  onPressed: _submitting ? null : _submitIssue,
                  child: Text(_submitting ? '提交中...' : '提交反馈'),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _IssueThreadScreen extends StatefulWidget {
  final AuthController authController;
  final String ticket;

  const _IssueThreadScreen({
    required this.authController,
    required this.ticket,
  });

  @override
  State<_IssueThreadScreen> createState() => _IssueThreadScreenState();
}

class _IssueThreadScreenState extends State<_IssueThreadScreen> {
  FeedbackThread? _thread;
  bool _loading = true;
  bool _sending = false;
  String? _error;
  final TextEditingController _replyCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _replyCtrl.dispose();
    super.dispose();
  }

  Future<void> _load({bool refresh = false}) async {
    setState(() {
      _loading = _thread == null;
      _error = null;
    });
    try {
      final t = await widget.authController.getIssueThread(
        widget.ticket,
        refresh: refresh,
      );
      if (!mounted) return;
      setState(() {
        _thread = t;
        _loading = false;
      });
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _loading = false;
      });
    }
  }

  Future<void> _sendReply() async {
    final text = _replyCtrl.text.trim();
    if (text.length < 2) {
      setState(() => _error = '补充内容至少 2 个字');
      return;
    }
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final updated = await widget.authController.replyIssue(widget.ticket, text);
      if (!mounted) return;
      _replyCtrl.clear();
      setState(() {
        _thread = updated;
        _sending = false;
      });
    } on AuthApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _sending = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final t = _thread;
    return Scaffold(
      backgroundColor: p.canvasBg,
      appBar: AppBar(
        backgroundColor: p.chromeBg,
        elevation: 0,
        scrolledUnderElevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back_ios_new, size: 18),
          color: p.accent,
          onPressed: () => Navigator.of(context).pop(),
        ),
        title: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              t?.title ?? widget.ticket,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: IosText.subheadline(color: p.label)
                  .copyWith(fontWeight: FontWeight.w600),
            ),
            Text(
              widget.ticket,
              style: IosText.caption2(color: p.secondaryLabel)
                  .copyWith(fontFeatures: IosText.tabular),
            ),
          ],
        ),
        centerTitle: true,
        actions: [
          if (t != null) ...[
            IconButton(
              icon: Icon(Icons.delete_outline_rounded, size: 21, color: p.red),
              tooltip: '删除工单',
              onPressed: () async {
                final ok = await showDialog<bool>(
                  context: context,
                  builder: (ctx) {
                    final dp = CelstColors.of(ctx);
                    return CelstAlertDialog(
                      title: Text('删除工单？', style: IosText.headline(color: dp.label)),
                      content: Text(
                        '确认删除当前工单「${t.title}」？删除后无法恢复。',
                        textAlign: TextAlign.center,
                        style: IosText.footnote(color: dp.secondaryLabel),
                      ),
                      actions: [
                        CelstAlertAction(
                          label: const Text('取消'),
                          onPressed: () => Navigator.of(ctx).pop(false),
                        ),
                        CelstAlertAction(
                          label: const Text('删除'),
                          isDestructive: true,
                          isDefault: true,
                          onPressed: () => Navigator.of(ctx).pop(true),
                        ),
                      ],
                    );
                  },
                );
                if (ok != true || !context.mounted) return;
                final messenger = ScaffoldMessenger.maybeOf(context);
                try {
                  await widget.authController.deleteIssue(widget.ticket);
                  if (!context.mounted) return;
                  Navigator.of(context).pop();
                  messenger?.showSnackBar(
                    SnackBar(content: Text('已删除工单：${widget.ticket}')),
                  );
                } on AuthApiException catch (e) {
                  messenger?.showSnackBar(SnackBar(content: Text(e.message)));
                } catch (_) {
                  messenger?.showSnackBar(
                    const SnackBar(content: Text('删除工单失败，请稍后重试')),
                  );
                }
              },
            ),
            IconButton(
              icon: Icon(Icons.ios_share_rounded, size: 20, color: p.accent),
              tooltip: '输出',
              onPressed: () async {
                final buf = StringBuffer()
                  ..writeln('【${t.categoryLabel}】${t.title} (${t.ticket})')
                  ..writeln('创建时间：${t.createdAt}');
                for (final m in t.messages) {
                  final who = m.role == 'maintainer' ? '官方' : '我';
                  buf.writeln('  [$who] ${m.text}');
                }
                await Clipboard.setData(
                  ClipboardData(text: buf.toString().trim()),
                );
                if (!context.mounted) return;
                ScaffoldMessenger.maybeOf(context)?.showSnackBar(
                  const SnackBar(content: Text('已输出当前工单并复制到剪贴板')),
                );
              },
            ),
          ],
          IconButton(
            icon: Icon(Icons.refresh_rounded, color: p.accent),
            onPressed: () => _load(refresh: true),
            tooltip: '刷新回复',
          ),
        ],
      ),
      body: SafeArea(
        top: false,
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : t == null
                ? Center(
                    child: Text(_error ?? '工单加载失败', style: IosText.footnote(color: p.red)),
                  )
                : Column(
                    children: [
                      Expanded(
                        child: ListView.builder(
                          padding: const EdgeInsets.all(16),
                          itemCount: t.messages.length,
                          itemBuilder: (ctx, i) {
                            final msg = t.messages[i];
                            final isOfficial = msg.isMaintainer;
                            return Align(
                              alignment: isOfficial
                                  ? Alignment.centerLeft
                                  : Alignment.centerRight,
                              child: Container(
                                margin: const EdgeInsets.only(bottom: 12),
                                constraints: const BoxConstraints(maxWidth: 320),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 14,
                                  vertical: 10,
                                ),
                                decoration: CelstShape.squircleDecoration(
                                  radius: IosRadius.md,
                                  color: isOfficial ? p.secondaryGroupedBg : p.accent,
                                  side: isOfficial
                                      ? BorderSide(color: p.borderSubtle, width: 0.6)
                                      : BorderSide.none,
                                ),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    if (isOfficial) ...[
                                      Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Text(
                                            'OpenCELST',
                                            style: IosText.caption2(color: p.label)
                                                .copyWith(fontWeight: FontWeight.w600),
                                          ),
                                          const SizedBox(width: 6),
                                          CelstPillBadge(
                                            label: '官方',
                                            color: Colors.white,
                                            backgroundColor: p.accent,
                                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                                            fontSize: 10,
                                            fontWeight: FontWeight.w600,
                                            tabular: false,
                                            minHeight: 18,
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 6),
                                    ],
                                    Text(
                                      msg.text,
                                      style: IosText.subheadline(
                                        color: isOfficial ? p.label : Colors.white,
                                      ).copyWith(height: 1.5),
                                    ),
                                  ],
                                ),
                              ),
                            );
                          },
                        ),
                      ),
                      if (_error != null)
                        Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                          child: Text(_error!, style: IosText.caption1(color: p.red)),
                        ),
                      Container(
                        padding: const EdgeInsets.fromLTRB(12, 8, 12, 12),
                        decoration: BoxDecoration(
                          color: p.chromeBg,
                          border: Border(top: BorderSide(color: p.separator, width: 0.5)),
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: TextField(
                                controller: _replyCtrl,
                                minLines: 1,
                                maxLines: 4,
                                style: IosText.subheadline(color: p.label),
                                decoration: InputDecoration(
                                  hintText: '补充说明...',
                                  hintStyle: IosText.subheadline(color: p.tertiaryLabel),
                                  border: InputBorder.none,
                                  contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            GlassButton(
                              variant: GlassButtonVariant.filled,
                              onPressed: _sending ? null : _sendReply,
                              child: Text(_sending ? '发送中' : '发送'),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
      ),
    );
  }
}
