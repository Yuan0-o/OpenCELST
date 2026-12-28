import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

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
                                  icon: Icons.auto_awesome_rounded,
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
                              icon: Icons.archive_outlined,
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
                      if (!isWeb) ...[
                        CelstGroupedList(
                          header: '客户端',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.tune_rounded,
                              iconBg: p.teal,
                              title: '高级',
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => const AdvancedSettingsPage(),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ],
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
                    icon: Icons.unarchive_outlined,
                    iconBg: p.accent,
                    title: '取消归档',
                    onTap: () {
                      Navigator.of(ctx).pop();
                      historyStore.setArchived(entry.id, false);
                    },
                  ),
                  CelstGroupedRow(
                    icon: Icons.delete_outline_rounded,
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

class AdvancedSettingsPage extends StatelessWidget {
  const AdvancedSettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '高级'),
          Expanded(
            child: Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: GlassSurface(
                  backdrop: false,
                  shape: CelstShape.squircle(IosRadius.lg),
                  padding: const EdgeInsets.all(24),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Container(
                        width: 52,
                        height: 52,
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.md,
                          color: p.accentSoft,
                        ),
                        child: Icon(
                          Icons.tune_rounded,
                          size: 26,
                          color: p.accent,
                        ),
                      ),
                      const SizedBox(height: 12),
                      Text(
                        '高级选项',
                        style: IosText.headline(color: p.label),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        '后续客户端高级功能将在此集中开放',
                        textAlign: TextAlign.center,
                        style: IosText.caption1(color: p.secondaryLabel),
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
                                      '绑定邮箱后自动解锁专属邀请码列表',
                                      textAlign: TextAlign.center,
                                      style: IosText.subheadline(
                                        color: p.secondaryLabel,
                                      ),
                                    ),
                                  )
                                else
                                  CelstGroupedList(
                                    header: '已邀请 ${summary.invitedCount} 位',
                                    children: summary.codes.map((item) {
                                      return CelstGroupedRow(
                                        icon: item.used
                                            ? Icons.check_circle_rounded
                                            : Icons.card_giftcard_rounded,
                                        iconBg: item.used ? p.green : p.accent,
                                        title: item.code,
                                        subtitle: item.used
                                            ? (item.usedByUsername ?? '已使用')
                                            : '可使用',
                                        showChevron: false,
                                        trailing: item.used
                                            ? Text(
                                                '已用',
                                                style: IosText.caption1(
                                                  color: p.secondaryLabel,
                                                ),
                                              )
                                            : Icon(
                                                Icons.copy_rounded,
                                                size: 17,
                                                color: p.accent,
                                              ),
                                        onTap: item.used
                                            ? null
                                            : () => _copy(item.code),
                                      );
                                    }).toList(),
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
