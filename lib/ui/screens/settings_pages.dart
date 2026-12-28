import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/ai/assistant_service.dart';
import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/history/exam_history_store.dart';
import '../../core/models/exam_result.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import 'pro_membership_page.dart';

class SettingsPage extends StatelessWidget {
  static const Key featuredThemeSwitchKey = ValueKey('settings-featured-theme-switch');

  final AuthController authController;
  final ExamHistoryStore? historyStore;
  final ThemeController? themeController;
  final bool isWeb;

  const SettingsPage({
    super.key,
    required this.authController,
    this.historyStore,
    this.themeController,
    this.isWeb = kIsWeb,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final tc = themeController ?? ThemeControllerScope.maybeOf(context);

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '设置'),
          Expanded(
            child: SingleChildScrollView(
              physics: const BouncingScrollPhysics(),
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
              child: Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 640),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (tc != null) ...[
                        AnimatedBuilder(
                          animation: tc,
                          builder: (context, _) {
                            final activeName = tc.featuredTheme?.name;
                            return CelstGroupedList(
                              header: '外观',
                              children: [
                                CelstGroupedRow(
                                  icon: Icons.palette_rounded,
                                  iconBg: p.accent,
                                  title: '特色主题',
                                  subtitle: (tc.featuredThemeEnabled &&
                                          activeName != null &&
                                          activeName.isNotEmpty)
                                      ? activeName
                                      : null,
                                  showChevron: false,
                                  trailing: Switch.adaptive(
                                    key: featuredThemeSwitchKey,
                                    value: tc.featuredThemeEnabled,
                                    onChanged: (val) =>
                                        tc.setFeaturedThemeEnabled(val),
                                  ),
                                  onTap: () => tc.setFeaturedThemeEnabled(
                                    !tc.featuredThemeEnabled,
                                  ),
                                ),
                              ],
                            );
                          },
                        ),
                        const SizedBox(height: 18),
                      ],
                      if (historyStore != null) ...[
                        CelstGroupedList(
                          header: '数据',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.inventory_2_rounded,
                              iconBg: p.indigo,
                              title: '已归档历史成绩',
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => ArchivedHistoryPage(
                                    historyStore: historyStore!,
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 18),
                      ],
                      CelstGroupedList(
                        header: '高级',
                        children: [
                          CelstGroupedRow(
                            icon: Icons.tune_rounded,
                            iconBg: p.teal,
                            title: '高级设置',
                            subtitle: 'AI 助学大模型接口配置',
                            showChevron: true,
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => const AdvancedSettingsPage(),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class ArchivedHistoryPage extends StatelessWidget {
  final ExamHistoryStore historyStore;

  const ArchivedHistoryPage({
    super.key,
    required this.historyStore,
  });

  String _fmtDate(DateTime dt) {
    final l = dt.toLocal();
    return '${l.year}-${l.month.toString().padLeft(2, '0')}-${l.day.toString().padLeft(2, '0')} '
        '${l.hour.toString().padLeft(2, '0')}:${l.minute.toString().padLeft(2, '0')}';
  }

  Future<void> _showActions(
    BuildContext context,
    ExamHistoryEntry entry,
  ) async {
    final p = CelstColors.of(context);
    await showCelstSheet<void>(
      context: context,
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                entry.paperTitle,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                textAlign: TextAlign.center,
                style: IosText.headline(color: p.label),
              ),
              const SizedBox(height: 12),
              CelstGroupedList(
                children: [
                  CelstGroupedRow(
                    icon: Icons.unarchive_rounded,
                    iconBg: p.accent,
                    title: '取消归档',
                    onTap: () {
                      Navigator.of(ctx).pop();
                      historyStore.setArchived(entry.id, false);
                    },
                  ),
                  CelstGroupedRow(
                    icon: Icons.delete_forever_rounded,
                    iconBg: p.red,
                    title: '删除记录',
                    onTap: () {
                      Navigator.of(ctx).pop();
                      historyStore.deleteEntry(entry.id);
                    },
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '已归档历史成绩'),
          Expanded(
            child: AnimatedBuilder(
              animation: historyStore,
              builder: (context, _) {
                final items = historyStore.archivedEntries;
                if (items.isEmpty) {
                  return Center(
                    child: Text(
                      '暂无已归档的历史成绩',
                      style: IosText.subheadline(color: p.secondaryLabel),
                    ),
                  );
                }
                return ListView.separated(
                  physics: const BouncingScrollPhysics(),
                  padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
                  itemCount: items.length,
                  separatorBuilder: (_, __) => const SizedBox(height: 10),
                  itemBuilder: (context, idx) {
                    final e = items[idx];
                    return Center(
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 640),
                        child: GestureDetector(
                          onLongPress: () => _showActions(context, e),
                          onTap: () => _showActions(context, e),
                          child: GlassSurface(
                            backdrop: false,
                            shape: CelstShape.squircle(IosRadius.md),
                            padding: const EdgeInsets.all(14),
                            child: Row(
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        e.paperTitle,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: IosText.headline(color: p.label)
                                            .copyWith(fontSize: 15),
                                      ),
                                      const SizedBox(height: 4),
                                      Text(
                                        '${e.displaySourceLabel} · ${e.section.shortLabel} · ${_fmtDate(e.createdAt)}',
                                        style: IosText.caption1(
                                          color: p.secondaryLabel,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                const SizedBox(width: 12),
                                Column(
                                  crossAxisAlignment: CrossAxisAlignment.end,
                                  children: [
                                    Text(
                                      e.section == ExamSection.full
                                          ? '${e.score20.round()}/20'
                                          : '${e.effectiveScore.toStringAsFixed(1)}/${e.effectiveFullScore.toInt()}',
                                      style: IosText.headline(color: p.accent)
                                          .copyWith(
                                        fontFeatures: IosText.tabular,
                                      ),
                                    ),
                                    Text(
                                      'A:${e.partA.toStringAsFixed(1)} B:${e.partB.toStringAsFixed(1)} C:${e.partC.toStringAsFixed(1)}',
                                      style: IosText.caption2(
                                        color: p.secondaryLabel,
                                      ).copyWith(fontFeatures: IosText.tabular),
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
                );
              },
            ),
          ),
        ],
      ),
    );
  }
}

class AdvancedSettingsPage extends StatefulWidget {
  const AdvancedSettingsPage({super.key});

  @override
  State<AdvancedSettingsPage> createState() => _AdvancedSettingsPageState();
}

class _AdvancedSettingsPageState extends State<AdvancedSettingsPage> {
  final TextEditingController _baseUrlCtrl = TextEditingController();
  final TextEditingController _apiKeyCtrl = TextEditingController();
  final TextEditingController _modelCtrl = TextEditingController();

  bool _useCustom = false;
  bool _obscureKey = true;
  bool _loading = true;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _baseUrlCtrl.dispose();
    _apiKeyCtrl.dispose();
    _modelCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final cfg = await AssistantCustomLlm.load();
    if (!mounted) return;
    setState(() {
      _useCustom = cfg.isActive;
      _baseUrlCtrl.text = cfg.baseUrl;
      _apiKeyCtrl.text = cfg.apiKey;
      _modelCtrl.text = cfg.model;
      _loading = false;
    });
  }

  Future<void> _save() async {
    if (_useCustom) {
      final url = _baseUrlCtrl.text.trim();
      if (!url.startsWith('https://')) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('自定义接口地址必须以 https:// 开头')),
        );
        return;
      }
      if (_apiKeyCtrl.text.trim().isEmpty) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('启用自定义模型前，请填写 API Key')),
        );
        return;
      }
    }
    setState(() => _saving = true);
    final cfg = _useCustom
        ? AssistantCustomLlm(
            baseUrl: _baseUrlCtrl.text.trim(),
            apiKey: _apiKeyCtrl.text.trim(),
            model: _modelCtrl.text.trim(),
          )
        : const AssistantCustomLlm();
    await cfg.save();
    if (!mounted) return;
    setState(() => _saving = false);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          cfg.isActive
              ? '已保存自定义模型：${cfg.model.isEmpty ? "默认模型" : cfg.model}'
              : '已切换为默认 Spark-X2.6-4B 大模型',
        ),
      ),
    );
  }

  Future<void> _resetDefault() async {
    await const AssistantCustomLlm().save();
    if (!mounted) return;
    setState(() {
      _useCustom = false;
      _baseUrlCtrl.clear();
      _apiKeyCtrl.clear();
      _modelCtrl.clear();
    });
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('已恢复默认内置 Spark-X2.6-4B 大模型')),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final activeSubtitle = _useCustom
        ? '自定义 OpenAI 兼容接口'
        : '当前使用内置 Spark-X2.6-4B 大模型（默认）';
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '高级设置'),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : SingleChildScrollView(
                    physics: const BouncingScrollPhysics(),
                    padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
                    child: Center(
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 640),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            CelstGroupedList(
                              header: 'AI 助学大模型接口',
                              footer: '默认走内置 Spark-X2.6-4B 大模型。替换自定义模型后，仍共享完全相同的内置提示词与学习档案上下文。',
                              children: [
                                CelstGroupedRow(
                                  icon: Icons.smart_toy_rounded,
                                  iconBg: p.indigo,
                                  title: '使用自定义大模型 API',
                                  subtitle: activeSubtitle,
                                  trailing: Switch.adaptive(
                                    value: _useCustom,
                                    onChanged: (v) =>
                                        setState(() => _useCustom = v),
                                  ),
                                  onTap: () =>
                                      setState(() => _useCustom = !_useCustom),
                                ),
                              ],
                            ),
                            if (_useCustom) ...[
                              const SizedBox(height: 16),
                              GlassSurface(
                                material: GlassMaterial.regular,
                                backdrop: false,
                                sheen: false,
                                elevated: false,
                                shape: CelstShape.squircle(
                                  IosRadius.md,
                                  side: BorderSide(
                                    color: p.borderSubtle,
                                    width: 0.6,
                                  ),
                                ),
                                padding: const EdgeInsets.all(16),
                                child: Column(
                                  crossAxisAlignment:
                                      CrossAxisAlignment.stretch,
                                  children: [
                                    Text(
                                      '接口规范说明',
                                      style: IosText.caption1(
                                        color: p.secondaryLabel,
                                      ).copyWith(fontWeight: FontWeight.w600),
                                    ),
                                    const SizedBox(height: 8),
                                    Container(
                                      padding: const EdgeInsets.all(12),
                                      decoration: CelstShape.squircleDecoration(
                                        radius: IosRadius.xs,
                                        color: p.tertiaryFill,
                                      ),
                                      child: Text(
                                        '• 兼容 OpenAI Chat Completions 规范\n'
                                        '• 请求方式：POST {接口地址}/chat/completions\n'
                                        '• 鉴权方式：Authorization: Bearer <API Key>\n'
                                        '• 流式协议：stream: true（SSE 逐段返回）\n'
                                        '• 安全要求：接口地址须为公网 https:// 地址\n'
                                        '• 提示词：与内置 Spark-X2.6-4B 大模型完全一致',
                                        style: IosText.caption1(
                                          color: p.secondaryLabel,
                                        ).copyWith(
                                          height: 1.5,
                                          fontFeatures: IosText.tabular,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 14),
                                    TextField(
                                      controller: _baseUrlCtrl,
                                      keyboardType: TextInputType.url,
                                      autocorrect: false,
                                      style: IosText.subheadline(color: p.label),
                                      decoration: celstGlassInputDecoration(
                                        p,
                                        labelText: '接口地址 (Base URL)',
                                        hintText: 'https://api.example.com/v1',
                                      ),
                                    ),
                                    const SizedBox(height: 12),
                                    TextField(
                                      controller: _apiKeyCtrl,
                                      obscureText: _obscureKey,
                                      autocorrect: false,
                                      enableSuggestions: false,
                                      style: IosText.subheadline(color: p.label),
                                      decoration: celstGlassInputDecoration(
                                        p,
                                        labelText: 'API Key',
                                        hintText: 'sk-…',
                                        suffixIcon: IconButton(
                                          onPressed: () => setState(
                                            () => _obscureKey = !_obscureKey,
                                          ),
                                          icon: Icon(
                                            _obscureKey
                                                ? Icons.visibility_outlined
                                                : Icons.visibility_off_outlined,
                                            size: 19,
                                            color: p.secondaryLabel,
                                          ),
                                        ),
                                      ),
                                    ),
                                    const SizedBox(height: 12),
                                    TextField(
                                      controller: _modelCtrl,
                                      autocorrect: false,
                                      style: IosText.subheadline(color: p.label),
                                      decoration: celstGlassInputDecoration(
                                        p,
                                        labelText: '模型名称 (Model)',
                                        hintText: '例如 deepseek-chat / gpt-4o-mini',
                                      ),
                                    ),
                                    const SizedBox(height: 16),
                                    SizedBox(
                                      height: IosSpacing.s44,
                                      child: GlassButton(
                                        variant: GlassButtonVariant.filled,
                                        onPressed: _saving ? null : _save,
                                        child: CelstOpticalText(
                                          _saving ? '保存中...' : '保存配置',
                                        ),
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ] else ...[
                              const SizedBox(height: 16),
                              SizedBox(
                                height: IosSpacing.s44,
                                child: GlassButton(
                                  variant: GlassButtonVariant.filled,
                                  onPressed: _saving ? null : _save,
                                  child: const CelstOpticalText('保存默认配置'),
                                ),
                              ),
                            ],
                            const SizedBox(height: 12),
                            Center(
                              child: GlassButton(
                                variant: GlassButtonVariant.plain,
                                onPressed: _resetDefault,
                                child: const CelstOpticalText('恢复默认 (Lite)'),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
          ),
        ],
      ),
    );
  }
}

class InviteCodesPage extends StatefulWidget {
  final AuthController authController;

  const InviteCodesPage({
    super.key,
    required this.authController,
  });

  @override
  State<InviteCodesPage> createState() => _InviteCodesPageState();
}

class _InviteCodesPageState extends State<InviteCodesPage> {
  InviteSummary? _summary;
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final res = await widget.authController.fetchInvites();
      if (!mounted) return;
      setState(() {
        _summary = res;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString().replaceFirst('Exception: ', '');
        _loading = false;
      });
    }
  }

  Future<void> _copy(String code) async {
    await Clipboard.setData(ClipboardData(text: code));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('已复制邀请码：$code')),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final summary = _summary;
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '邀请码'),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _error != null
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              _error!,
                              style: IosText.subheadline(color: p.redText),
                            ),
                            const SizedBox(height: 12),
                            GlassButton(
                              variant: GlassButtonVariant.glass,
                              onPressed: _load,
                              child: const Text('重试'),
                            ),
                          ],
                        ),
                      )
                    : SingleChildScrollView(
                        physics: const BouncingScrollPhysics(),
                        padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
                        child: Center(
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 640),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                if (summary == null || !summary.emailBound)
                                  GlassSurface(
                                    backdrop: false,
                                    shape: CelstShape.squircle(IosRadius.lg),
                                    padding: const EdgeInsets.all(20),
                                    child: Text(
                                      '绑定邮箱后自动解锁你的唯一专属邀请码',
                                      textAlign: TextAlign.center,
                                      style: IosText.subheadline(
                                        color: p.secondaryLabel,
                                      ),
                                    ),
                                  )
                                else
                                  GlassSurface(
                                    material: GlassMaterial.regular,
                                    backdrop: false,
                                    sheen: true,
                                    shape: CelstShape.squircle(
                                      IosRadius.lg,
                                      side: BorderSide(
                                        color: p.borderSubtle,
                                        width: 0.7,
                                      ),
                                    ),
                                    padding: const EdgeInsets.all(22),
                                    child: Column(
                                      crossAxisAlignment: CrossAxisAlignment.stretch,
                                      children: [
                                        Row(
                                          children: [
                                            Container(
                                              width: 38,
                                              height: 38,
                                              alignment: Alignment.center,
                                              decoration: CelstShape.squircleDecoration(
                                                radius: IosRadius.sm,
                                                color: p.pink.withValues(
                                                  alpha: p.isDark ? 0.24 : 0.14,
                                                ),
                                              ),
                                              child: Icon(
                                                Icons.confirmation_number_rounded,
                                                size: 20,
                                                color: p.pink,
                                              ),
                                            ),
                                            const SizedBox(width: 12),
                                            Expanded(
                                              child: Column(
                                                crossAxisAlignment: CrossAxisAlignment.start,
                                                children: [
                                                  Text(
                                                    '我的专属邀请码',
                                                    style: IosText.headline(color: p.label),
                                                  ),
                                                  const SizedBox(height: 2),
                                                  Text(
                                                    '已邀请 ${summary.invitedCount} 位好友',
                                                    style: IosText.caption1(color: p.secondaryLabel)
                                                        .copyWith(fontFeatures: IosText.tabular),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ],
                                        ),
                                        const SizedBox(height: 18),
                                        Container(
                                          padding: const EdgeInsets.symmetric(
                                            horizontal: 16,
                                            vertical: 18,
                                          ),
                                          alignment: Alignment.center,
                                          decoration: CelstShape.squircleDecoration(
                                            radius: IosRadius.md,
                                            color: p.tertiaryFill,
                                            side: BorderSide(
                                              color: p.borderSubtle,
                                              width: 0.6,
                                            ),
                                          ),
                                          child: SelectableText(
                                            summary.primaryCode.isNotEmpty
                                                ? summary.primaryCode
                                                : '暂无',
                                            style: IosText.title1(color: p.accent).copyWith(
                                              letterSpacing: 3.0,
                                              fontFeatures: IosText.tabular,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(height: 16),
                                        SizedBox(
                                          height: IosSpacing.s44,
                                          child: GlassButton(
                                            variant: GlassButtonVariant.filled,
                                            onPressed: summary.primaryCode.isEmpty
                                                ? null
                                                : () => _copy(summary.primaryCode),
                                            child: const CelstOpticalText('复制邀请码'),
                                          ),
                                        ),
                                        const SizedBox(height: 10),
                                        Text(
                                          '每位用户仅拥有一个专属唯一邀请码，更多权益规则敬请期待。',
                                          textAlign: TextAlign.center,
                                          style: IosText.caption1(color: p.secondaryLabel),
                                        ),
                                      ],
                                    ),
                                  ),
                              ],
                            ),
                          ),
                        ),
                      ),
          ),
        ],
      ),
    );
  }
}
