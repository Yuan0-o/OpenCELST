import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/ai/ai_provider_channel.dart';
import '../../core/ai/assistant_service.dart';
import '../../core/ai/base_model_settings.dart';
import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/auth/auth_http_client.dart';
import '../../core/browser/in_app_browser_store.dart';
import '../../core/history/exam_history_store.dart';
import '../../core/models/exam_result.dart';
import '../../core/network/cf_ip_accelerator.dart';
import '../../core/network/cf_ip_config.dart';
import '../../core/update/app_update_manager.dart';
import '../../core/update/app_update_types.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/desktop_layout_mode.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import '../widgets/collapsible_history_list.dart';
import 'in_app_browser_screen.dart';
import 'pro_membership_page.dart';

class SettingsPage extends StatefulWidget {
  static const Key featuredThemeSwitchKey = ValueKey('settings-featured-theme-switch');

  final AuthController authController;
  final ExamHistoryStore? historyStore;
  final AppUpdateManager? updateManager;
  final ThemeController? themeController;
  final bool isWeb;
  final bool? isAndroidOverride;
  final VoidCallback? onDeleteAccount;

  const SettingsPage({
    super.key,
    required this.authController,
    this.historyStore,
    this.updateManager,
    this.themeController,
    this.isWeb = kIsWeb,
    this.isAndroidOverride,
    this.onDeleteAccount,
  });

  @override
  State<SettingsPage> createState() => _SettingsPageState();
}

class _SettingsPageState extends State<SettingsPage> {
  @override
  void initState() {
    super.initState();
    final inTestBinding = WidgetsBinding.instance.runtimeType
        .toString()
        .contains('TestWidgetsFlutterBinding');
    if (!inTestBinding) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        final tc =
            widget.themeController ?? ThemeControllerScope.maybeOf(context);
        final apiBase = widget.authController.apiBaseUrl;
        if (tc != null && apiBase.trim().isNotEmpty) {
          unawaited(
            tc.refreshFeaturedThemeIfStale(
              apiBase,
              maxAge: const Duration(seconds: 15),
            ),
          );
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isWeb = widget.isWeb;
    final tc = widget.themeController ?? ThemeControllerScope.maybeOf(context);
    final um = widget.updateManager ?? AppUpdateManager.shared;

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
                      if (tc != null)
                        AnimatedBuilder(
                          animation: tc,
                          builder: (context, _) {
                            final currentFeatured = tc.featuredTheme;
                            if (currentFeatured == null) {
                              return const SizedBox.shrink();
                            }
                            final themeLabel = currentFeatured.displayLabel;
                            final rowTitle = themeLabel.isNotEmpty
                                ? '特色主题•$themeLabel'
                                : '特色主题';
                            return Column(
                              crossAxisAlignment: CrossAxisAlignment.stretch,
                              children: [
                                CelstGroupedList(
                                  header: '外观',
                                  children: [
                                    CelstGroupedRow(
                                      icon: Icons.palette_rounded,
                                      iconBg: p.accent,
                                      title: rowTitle,
                                      titleMaxLines: 1,
                                      titleOverflow: TextOverflow.ellipsis,
                                      showChevron: false,
                                      trailing: Switch.adaptive(
                                        key: SettingsPage.featuredThemeSwitchKey,
                                        value: tc.featuredThemeEnabled,
                                        onChanged: (val) =>
                                            tc.setFeaturedThemeEnabled(val),
                                      ),
                                      onTap: () => tc.setFeaturedThemeEnabled(
                                        !tc.featuredThemeEnabled,
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 18),
                              ],
                            );
                          },
                        ),
                      if (widget.historyStore != null) ...[
                        CelstGroupedList(
                          header: '数据',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.inventory_2_rounded,
                              iconBg: p.indigo,
                              title: '已归档历史成绩',
                              showChevron: true,
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => ArchivedHistoryPage(
                                    historyStore: widget.historyStore!,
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
                          header: '工具',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.public_rounded,
                              iconBg: p.accent,
                              title: '内置浏览器',
                              showChevron: true,
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) =>
                                      const InAppBrowserSettingsPage(),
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
                            showChevron: true,
                            onTap: () => Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => AdvancedSettingsPage(
                                  apiBaseUrl: widget.authController.apiBaseUrl,
                                  authController: widget.authController,
                                  updateManager: um,
                                  isWeb: isWeb,
                                  isAndroidOverride: widget.isAndroidOverride,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                      if (!isWeb &&
                          (widget.isAndroidOverride ??
                              DesktopLayoutPreference.isAndroidPlatform)) ...[
                        const SizedBox(height: 18),
                        AnimatedBuilder(
                          animation: DesktopLayoutPreference.shared,
                          builder: (context, _) {
                            final mode = DesktopLayoutPreference.shared.mode;
                            return CelstGroupedList(
                              header: '显示模式',
                              children: [
                                CelstGroupedRow(
                                  icon: Icons.tablet_android_rounded,
                                  iconBg: p.indigo,
                                  title: '电脑显示模式',
                                  showChevron: false,
                                  trailing: Switch.adaptive(
                                    value: mode == DesktopLayoutMode.desktop,
                                    onChanged: (val) => DesktopLayoutPreference
                                        .shared
                                        .setMode(val
                                            ? DesktopLayoutMode.desktop
                                            : DesktopLayoutMode.mobile),
                                  ),
                                  onTap: () => DesktopLayoutPreference.shared
                                      .setMode(mode == DesktopLayoutMode.desktop
                                          ? DesktopLayoutMode.mobile
                                          : DesktopLayoutMode.desktop),
                                ),
                              ],
                            );
                          },
                        ),
                      ],
                      if (widget.authController.user != null &&
                          widget.onDeleteAccount != null) ...[
                        const SizedBox(height: 18),
                        CelstGroupedList(
                          header: '其它',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.warning_amber_rounded,
                              iconBg: p.red,
                              title: '危险操作',
                              showChevron: true,
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => _DangerZonePage(
                                    onDeleteAccount: widget.onDeleteAccount!,
                                  ),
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
                return SingleChildScrollView(
                  physics: const BouncingScrollPhysics(),
                  padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
                  child: Center(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 640),
                      child: CollapsibleHistoryList(
                        entries: items,
                        itemBuilder: (e) => Padding(
                          padding: const EdgeInsets.only(bottom: 10),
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
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          e.paperTitle,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style:
                                              IosText.headline(color: p.label)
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
                      ),
                    ),
                  ),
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
  static const Key gradingEqualizeKey = ValueKey('adv-grading-equalize');
  static const Key shizukuSwitchKey = ValueKey('adv-shizuku-switch');
  static const Key cfAccelSwitchKey = ValueKey('adv-cf-accel-switch');
  static const Key cfAccelProbeKey = ValueKey('adv-cf-accel-probe');
  static const Key cfAccelCustomIpKey = ValueKey('adv-cf-accel-custom-ip');
  static const Key customApiSwitchKey = ValueKey('adv-custom-api-switch');
  static const Key customApiExpandToggleKey =
      ValueKey('adv-custom-api-expand-toggle');
  static const Key customApiFetchButtonKey =
      ValueKey('adv-custom-api-fetch-btn');
  static const Key customApiRepickButtonKey =
      ValueKey('adv-custom-api-repick-btn');

  static Key paperModelRowKey(String id) => ValueKey('adv-paper-model-$id');
  static Key gradingModelRowKey(String id) => ValueKey('adv-grading-model-$id');
  static Key gradingSliderKey(String id) => ValueKey('adv-grading-slider-$id');
  static Key assistantModelRowKey(String id) =>
      ValueKey('adv-assistant-model-$id');

  final String? apiBaseUrl;
  final AuthController? authController;
  final AppUpdateManager? updateManager;
  final CfIpAccelerator? cfAccelerator;
  final bool isWeb;
  final bool? isAndroidOverride;
  final Future<List<String>> Function({
    required String baseUrl,
    required String apiKey,
    required String protocol,
  })? fetchCustomModelsOverride;

  const AdvancedSettingsPage({
    super.key,
    this.apiBaseUrl,
    this.authController,
    this.updateManager,
    this.cfAccelerator,
    this.isWeb = kIsWeb,
    this.isAndroidOverride,
    this.fetchCustomModelsOverride,
  });

  @override
  State<AdvancedSettingsPage> createState() => _AdvancedSettingsPageState();
}

class _AdvancedSettingsPageState extends State<AdvancedSettingsPage> {
  final TextEditingController _baseUrlCtrl = TextEditingController();
  final TextEditingController _apiKeyCtrl = TextEditingController();
  final TextEditingController _modelCtrl = TextEditingController();

  List<BaseModelInfo> _catalog = BaseModelCatalog.builtinModels;
  BaseModelSettings _baseModels = const BaseModelSettings();
  List<String> _selectedCustomModels = const [];
  List<String> _lastFetchedCustomModels = const [];
  String _customProtocol = 'openai';
  bool _fetchingModels = false;
  String? _fetchModelsError;
  bool _useCustom = false;
  bool _customApiExpanded = false;
  bool _obscureKey = true;
  bool _loading = true;
  bool _saving = false;

  AppUpdateManager get _updateManager =>
      widget.updateManager ?? AppUpdateManager.shared;

  CfIpAccelerator get _cfAccel =>
      widget.cfAccelerator ?? CfIpAccelerator.shared;

  bool get _isAndroidPlatform =>
      !widget.isWeb && (widget.isAndroidOverride ?? _updateManager.isAndroid);

  bool get _showAndroidShizuku =>
      _isAndroidPlatform && _updateManager.shizukuStatus.isInstalled;

  bool get _showCfAccel => !widget.isWeb;

  Future<void> _toggleCfAccel(bool enabled) async {
    triggerIosHaptic(selection: true);
    await _cfAccel.setEnabled(enabled, apiBaseUrl: widget.apiBaseUrl);
    if (!mounted) return;
    CelstToast.show(context, enabled ? '已开启 CF 优选 IP 加速' : '已关闭 CF 优选 IP 加速');
  }

  Future<void> _runCfProbe() async {
    if (_cfAccel.probing) return;
    triggerIosHaptic(selection: true);
    final result = await _cfAccel.rebenchmarkNow(apiBaseUrl: widget.apiBaseUrl);
    if (!mounted) return;
    if (result != null && result.ok) {
      CelstToast.show(
        context,
        '已切换至 ${result.ip}（${result.latencyMs}ms）',
      );
    } else {
      CelstToast.show(context, '测速未找到可用节点，已使用系统默认解析');
    }
  }

  Future<void> _editCfCustomIp() async {
    final p = CelstColors.of(context);
    final ctrl = TextEditingController(text: _cfAccel.customIp);
    try {
      final result = await showDialog<String>(
        context: context,
        builder: (dialogCtx) => CelstAlertDialog(
          title: const Text('自定义优选 IP'),
          content: TextField(
            controller: ctrl,
            keyboardType: TextInputType.url,
            autocorrect: false,
            style: IosText.subheadline(color: p.label),
            decoration: celstGlassInputDecoration(
              p,
              labelText: 'IPv4 地址',
              hintText: '例如 104.16.132.229',
            ),
          ),
          actions: [
            if (_cfAccel.customIp.isNotEmpty)
              CelstAlertAction(
                label: const Text('清除'),
                isDestructive: true,
                onPressed: () => Navigator.of(dialogCtx).pop(''),
              ),
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(dialogCtx).pop(null),
            ),
            CelstAlertAction(
              label: const Text('保存'),
              isDefault: true,
              onPressed: () => Navigator.of(dialogCtx).pop(ctrl.text.trim()),
            ),
          ],
        ),
      );
      if (result == null) return;
      if (result.isNotEmpty && !CfIpValidator.isValidIpv4(result)) {
        if (!mounted) return;
        CelstToast.show(context, '请输入有效的 IPv4 地址');
        return;
      }
      final ok = await _cfAccel.setCustomIp(result);
      if (!mounted) return;
      if (!ok) {
        CelstToast.show(context, '请输入有效的 IPv4 地址');
        return;
      }
      CelstToast.show(
        context,
        result.isEmpty ? '已恢复自动优选节点' : '已设定自定义节点 $result',
      );
    } finally {
      ctrl.dispose();
    }
  }

  @override
  void initState() {
    super.initState();
    _load();
    if (_isAndroidPlatform) {
      if (!_updateManager.initialized) {
        unawaited(_updateManager.initialize());
      } else {
        unawaited(_updateManager.refreshShizukuStatus());
      }
    }
  }

  Future<void> _toggleShizuku(bool enabled) async {
    final status = await _updateManager.setShizukuEnabled(enabled);
    if (!mounted) return;
    if (!enabled) {
      if (status == ShizukuStatus.ready) {
        CelstToast.show(
          context,
          'Shizuku 已授权，更新将自动通过 Shizuku 安装（如需停用请在 Shizuku 中取消授权）',
        );
      } else {
        CelstToast.show(context, '已关闭 Shizuku 自动更新，将使用系统安装器');
      }
      return;
    }
    switch (status) {
      case ShizukuStatus.ready:
        CelstToast.show(context, 'Shizuku 已授权，更新将静默安装升级');
        break;
      case ShizukuStatus.permissionRequired:
        CelstToast.show(context, '未授予 Shizuku 权限，更新时将自动回退系统安装器');
        break;
      case ShizukuStatus.notRunning:
        CelstToast.show(context, 'Shizuku 未启动，更新时将自动回退系统安装器');
        break;
      case ShizukuStatus.notInstalled:
      case ShizukuStatus.unsupported:
        CelstToast.show(context, '未检测到可用环境，将使用系统安装器');
        break;
    }
  }

  @override
  void dispose() {
    _baseUrlCtrl.dispose();
    _apiKeyCtrl.dispose();
    _modelCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final results = await Future.wait<Object>([
      AssistantCustomLlm.load(),
      BaseModelSettings.load(),
    ]);
    final cfg = results[0] as AssistantCustomLlm;
    final models = results[1] as BaseModelSettings;
    if (!mounted) return;
    final hasConfiguredCustom = cfg.isActive &&
        cfg.baseUrl.trim().isNotEmpty &&
        cfg.apiKey.trim().isNotEmpty;
    setState(() {
      _useCustom = cfg.isActive;
      _customApiExpanded = cfg.isActive && !hasConfiguredCustom;
      _customProtocol =
          (cfg.protocol == 'anthropic' || cfg.protocol == 'gemini')
              ? cfg.protocol
              : 'openai';
      _baseUrlCtrl.text = cfg.baseUrl;
      _apiKeyCtrl.text = cfg.apiKey;
      _modelCtrl.text = cfg.model;
      _baseModels = models;
      _selectedCustomModels = List<String>.from(models.selectedCustomModels);
      _lastFetchedCustomModels = const [];
      _loading = false;
    });
    final baseUrl = widget.apiBaseUrl?.trim() ?? '';
    if (baseUrl.isNotEmpty) {
      unawaited(_refreshCatalog(baseUrl));
    }
  }

  Future<void> _refreshCatalog(String baseUrl) async {
    final remote = await BaseModelCatalog.fetchCatalog(baseUrl);
    if (!mounted) return;
    setState(() => _catalog = remote);
  }

  Color _modelColor(CelstPalette p, BaseModelInfo info, int index) {
    if (info.id == BaseModelCatalog.sparkId) return p.accent;
    final palette = [p.accent, p.indigo, p.teal, p.orange, p.green, p.purple];
    return palette[index % palette.length];
  }

  IconData _modelIcon(BaseModelInfo info) {
    if (info.id == BaseModelCatalog.sparkId) return Icons.auto_awesome_rounded;
    return Icons.hub_rounded;
  }

  Future<void> _fetchCustomModels() async {
    final url = _baseUrlCtrl.text.trim();
    final key = _apiKeyCtrl.text.trim();
    if (!url.startsWith('https://')) {
      setState(() => _fetchModelsError = '请先填写以 https:// 开头的接口地址');
      return;
    }
    if (key.isEmpty) {
      setState(() => _fetchModelsError = '请先填写 API Key');
      return;
    }
    final auth = widget.authController;
    final fetchOverride = widget.fetchCustomModelsOverride;
    if (fetchOverride == null && auth == null) {
      setState(() => _fetchModelsError = '请先登录后再拉取模型列表');
      return;
    }
    setState(() {
      _fetchingModels = true;
      _fetchModelsError = null;
    });
    try {
      final list = fetchOverride != null
          ? await fetchOverride(
              baseUrl: url,
              apiKey: key,
              protocol: _customProtocol,
            )
          : await AssistantService(
              auth!,
              clientFactory: createAuthHttpClient,
            ).fetchCustomModels(
              baseUrl: url,
              apiKey: key,
              protocol: _customProtocol,
            );
      if (!mounted) return;
      final fetched = <String>[];
      for (final raw in list) {
        final name = raw.trim();
        if (name.isNotEmpty && !fetched.contains(name)) {
          fetched.add(name);
        }
      }
      setState(() {
        _fetchingModels = false;
        _lastFetchedCustomModels = fetched;
        _fetchModelsError = fetched.isEmpty ? '接口未返回可用模型' : null;
      });
      if (fetched.isEmpty) return;
      await _openFetchedModelsPicker(fetched);
    } on AssistantException catch (e) {
      if (!mounted) return;
      setState(() {
        _fetchingModels = false;
        _fetchModelsError = e.message;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _fetchingModels = false;
        _fetchModelsError = '网络请求失败，请检查地址与网络';
      });
    }
  }

  Future<void> _openFetchedModelsPicker(List<String> fetchedModels) async {
    final chosen = await _showFetchedModelsPickerDialog(fetchedModels);
    if (!mounted || chosen == null) return;
    _applySelectedCustomModels(chosen, fetchedModels: fetchedModels);
  }

  Future<List<String>?> _showFetchedModelsPickerDialog(
    List<String> fetchedModels,
  ) async {
    final initialPicked = fetchedModels
        .where((m) => _selectedCustomModels.contains(m))
        .toSet();
    final picked = Set<String>.from(initialPicked);
    var query = '';
    return showDialog<List<String>>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setDlg) {
            final q = query.trim().toLowerCase();
            final filtered = q.isEmpty
                ? fetchedModels
                : fetchedModels
                    .where((m) => m.toLowerCase().contains(q))
                    .toList(growable: false);
            final allFilteredSelected = filtered.isNotEmpty &&
                filtered.every((m) => picked.contains(m));
            return CelstAlertDialog(
              material: GlassMaterial.modal,
              maxWidth: 420,
              scrollable: false,
              title: Text(
                '选择要添加的模型',
                style: IosText.headline(color: p.label),
              ),
              content: SizedBox(
                width: double.maxFinite,
                height: 380,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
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
                      onChanged: (v) => setDlg(() => query = v),
                    ),
                    const SizedBox(height: IosSpacing.s8),
                    Row(
                      children: [
                        Text(
                          '已选 ${picked.length} / ${fetchedModels.length}',
                          style: IosText.caption1(color: p.secondaryLabel)
                              .copyWith(
                            fontFeatures: IosText.tabular,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        const Spacer(),
                        if (filtered.isNotEmpty)
                          MouseRegion(
                            cursor: SystemMouseCursors.click,
                            child: InkWell(
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                              splashFactory: NoSplash.splashFactory,
                              highlightColor: Colors.transparent,
                              onTap: () {
                                triggerIosHaptic(selection: true);
                                setDlg(() {
                                  if (allFilteredSelected) {
                                    picked.removeAll(filtered);
                                  } else {
                                    picked.addAll(filtered);
                                  }
                                });
                              },
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: IosSpacing.s12,
                                  vertical: IosSpacing.s4,
                                ),
                                decoration: BoxDecoration(
                                  color: p.accentSoft,
                                  borderRadius:
                                      BorderRadius.circular(IosRadius.capsule),
                                ),
                                child: CelstOpticalText(
                                  allFilteredSelected ? '取消全选' : '全选',
                                  style: IosText.caption1(color: p.accent)
                                      .copyWith(fontWeight: FontWeight.w600),
                                ),
                              ),
                            ),
                          ),
                        if (picked.isNotEmpty) ...[
                          const SizedBox(width: IosSpacing.s8),
                          MouseRegion(
                            cursor: SystemMouseCursors.click,
                            child: InkWell(
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                              splashFactory: NoSplash.splashFactory,
                              highlightColor: Colors.transparent,
                              onTap: () {
                                triggerIosHaptic(selection: true);
                                setDlg(picked.clear);
                              },
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: IosSpacing.s12,
                                  vertical: IosSpacing.s4,
                                ),
                                decoration: BoxDecoration(
                                  color: p.tertiaryFill,
                                  borderRadius:
                                      BorderRadius.circular(IosRadius.capsule),
                                ),
                                child: CelstOpticalText(
                                  '清空',
                                  style:
                                      IosText.caption1(color: p.secondaryLabel)
                                          .copyWith(
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: IosSpacing.s8),
                    Expanded(
                      child: filtered.isEmpty
                          ? Center(
                              child: Text(
                                '无匹配模型',
                                style:
                                    IosText.footnote(color: p.secondaryLabel),
                              ),
                            )
                          : ListView.separated(
                              physics: const BouncingScrollPhysics(),
                              itemCount: filtered.length,
                              separatorBuilder: (_, __) => Divider(
                                height: 0.5,
                                thickness: 0.5,
                                color: p.separator,
                              ),
                              itemBuilder: (_, idx) {
                                final m = filtered[idx];
                                final selected = picked.contains(m);
                                return InkWell(
                                  splashFactory: NoSplash.splashFactory,
                                  highlightColor: Colors.transparent,
                                  onTap: () {
                                    triggerIosHaptic(selection: true);
                                    setDlg(() {
                                      if (selected) {
                                        picked.remove(m);
                                      } else {
                                        picked.add(m);
                                      }
                                    });
                                  },
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: IosSpacing.s8,
                                      vertical: IosSpacing.s12,
                                    ),
                                    child: Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            m,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: IosText.subheadline(
                                              color: selected
                                                  ? p.accent
                                                  : p.label,
                                            ).copyWith(
                                              fontWeight: selected
                                                  ? FontWeight.w600
                                                  : FontWeight.w400,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(width: IosSpacing.s8),
                                        Icon(
                                          selected
                                              ? Icons.check_circle_rounded
                                              : Icons
                                                  .radio_button_unchecked_rounded,
                                          size: 20,
                                          color: selected
                                              ? p.accent
                                              : p.tertiaryLabel,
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
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('取消'),
                  onPressed: () => Navigator.of(ctx).pop(null),
                ),
                CelstAlertAction(
                  label: Text(
                    picked.isEmpty ? '确定' : '确定 (${picked.length})',
                  ),
                  isDefault: true,
                  onPressed: (picked.isEmpty && initialPicked.isEmpty)
                      ? null
                      : () => Navigator.of(ctx).pop([
                            for (final m in fetchedModels)
                              if (picked.contains(m)) m,
                          ]),
                ),
              ],
            );
          },
        );
      },
    );
  }

  void _applySelectedCustomModels(
    List<String> chosen, {
    required List<String> fetchedModels,
  }) {
    final currentDefault = _modelCtrl.text.trim();
    if (chosen.isNotEmpty) {
      if (currentDefault.isEmpty || !chosen.contains(currentDefault)) {
        _modelCtrl.text = chosen.first;
      }
    } else if (fetchedModels.contains(currentDefault)) {
      _modelCtrl.text = '';
    }
    final nextDefaultModel = _modelCtrl.text.trim();
    final customList = <String>[
      ...chosen,
      if (nextDefaultModel.isNotEmpty && !chosen.contains(nextDefaultModel))
        nextDefaultModel,
    ];
    final validIds = _useCustom
        ? customList.map(BaseModelCatalog.customModelId).toSet()
        : const <String>{};
    final nextBase = _baseModels
        .setSelectedCustomModels(chosen)
        .pruneUnavailableCustomModels(validIds);
    setState(() {
      _selectedCustomModels = List<String>.from(chosen);
      _baseModels = nextBase;
    });
    final url = _baseUrlCtrl.text.trim();
    final key = _apiKeyCtrl.text.trim();
    if (url.startsWith('https://') && key.isNotEmpty) {
      final cfg = AssistantCustomLlm(
        enabled: _useCustom,
        protocol: _customProtocol,
        baseUrl: url,
        apiKey: key,
        model: nextDefaultModel,
      );
      unawaited(cfg.save());
    }
    unawaited(nextBase.save());
    CelstToast.show(
      context,
      chosen.isEmpty ? '已清空自定义模型列表' : '已添加 ${chosen.length} 个自定义模型',
    );
  }

  void _setUseCustom(bool v) {
    triggerIosHaptic(selection: true);
    final nextBase = v
        ? _baseModels
        : _baseModels.pruneUnavailableCustomModels(const {});
    setState(() {
      _useCustom = v;
      _customApiExpanded = v;
      _baseModels = nextBase;
    });
    if (!v) unawaited(nextBase.save());
  }

  void _persistCustomConfigIfValid(String selectedId) {
    if (!BaseModelCatalog.isCustomModelId(selectedId) || !_useCustom) return;
    final url = _baseUrlCtrl.text.trim();
    final key = _apiKeyCtrl.text.trim();
    if (!url.startsWith('https://') || key.isEmpty) return;
    final extracted = BaseModelCatalog.extractCustomModelName(selectedId);
    final cfg = AssistantCustomLlm(
      enabled: true,
      protocol: _customProtocol,
      baseUrl: url,
      apiKey: key,
      model: _modelCtrl.text.trim().isNotEmpty
          ? _modelCtrl.text.trim()
          : extracted,
    );
    unawaited(cfg.save());
  }

  void _selectPaperModel(String id) {
    if (_baseModels.paperModelId == id) return;
    triggerIosHaptic(selection: true);
    final next = _baseModels.selectPaperModel(id);
    setState(() => _baseModels = next);
    unawaited(next.save());
    _persistCustomConfigIfValid(id);
  }

  void _selectAssistantModel(String id) {
    if (_baseModels.assistantModelId == id) return;
    triggerIosHaptic(selection: true);
    final next = _baseModels.selectAssistantModel(id);
    setState(() => _baseModels = next);
    unawaited(next.save());
    _persistCustomConfigIfValid(id);
  }

  void _toggleGradingModel(String id) {
    final isSelected = _baseModels.isGradingModelSelected(id);
    if (isSelected && _baseModels.gradingWeights.length <= 1) {
      CelstToast.show(context, '至少需要保留一个评分模型');
      return;
    }
    triggerIosHaptic(selection: true);
    final next = _baseModels.toggleGradingModel(id);
    setState(() => _baseModels = next);
    unawaited(next.save());
    if (!isSelected) {
      _persistCustomConfigIfValid(id);
    }
  }

  void _equalizeGradingWeights() {
    triggerIosHaptic(selection: true);
    final next = _baseModels.equalizeGradingWeights();
    setState(() => _baseModels = next);
    unawaited(next.save());
  }

  String? _visibleModelBadge(BaseModelInfo info) {
    final badge = info.badge?.trim();
    if (badge == null || badge.isEmpty || badge == '内置') return null;
    return badge;
  }

  Widget _buildModelBadge(CelstPalette p, BaseModelInfo info) {
    final badge = _visibleModelBadge(info);
    if (badge == null) return const SizedBox.shrink();
    return CelstPillBadge(
      label: badge,
      color: info.isUnverified ? p.orangeText : p.accent,
      backgroundColor: info.isUnverified ? p.orangeBg : p.accentSoft,
    );
  }

  Future<void> _showSingleModelPickerDialog({
    required String title,
    required List<BaseModelInfo> models,
    required String selectedId,
    required ValueChanged<String> onSelect,
  }) async {
    var query = '';
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setDlg) {
            final q = query.trim().toLowerCase();
            final filtered = q.isEmpty
                ? models
                : models
                    .where(
                      (m) =>
                          m.name.toLowerCase().contains(q) ||
                          m.id.toLowerCase().contains(q),
                    )
                    .toList(growable: false);
            return CelstAlertDialog(
              material: GlassMaterial.modal,
              maxWidth: 420,
              scrollable: false,
              title: Text(title, style: IosText.headline(color: p.label)),
              content: SizedBox(
                width: double.maxFinite,
                height: 360,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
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
                      onChanged: (v) => setDlg(() => query = v),
                    ),
                    const SizedBox(height: IosSpacing.s12),
                    Expanded(
                      child: filtered.isEmpty
                          ? Center(
                              child: Text(
                                '无匹配模型',
                                style:
                                    IosText.footnote(color: p.secondaryLabel),
                              ),
                            )
                          : ListView.separated(
                              physics: const BouncingScrollPhysics(),
                              itemCount: filtered.length,
                              separatorBuilder: (_, __) => Divider(
                                height: 0.5,
                                thickness: 0.5,
                                color: p.separator,
                              ),
                              itemBuilder: (_, idx) {
                                final m = filtered[idx];
                                final selected = m.id == selectedId;
                                return InkWell(
                                  onTap: () {
                                    onSelect(m.id);
                                    Navigator.of(ctx).pop();
                                  },
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: IosSpacing.s8,
                                      vertical: IosSpacing.s12,
                                    ),
                                    child: Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            m.name,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: IosText.subheadline(
                                              color: selected
                                                  ? p.accent
                                                  : p.label,
                                            ).copyWith(
                                              fontWeight: selected
                                                  ? FontWeight.w600
                                                  : FontWeight.w400,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(width: IosSpacing.s8),
                                        Icon(
                                          selected
                                              ? Icons.check_circle_rounded
                                              : Icons
                                                  .radio_button_unchecked_rounded,
                                          size: 20,
                                          color: selected
                                              ? p.accent
                                              : p.tertiaryLabel,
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
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('关闭'),
                  onPressed: () => Navigator.of(ctx).pop(),
                ),
              ],
            );
          },
        );
      },
    );
  }

  Future<void> _showGradingModelsPickerDialog(
    List<BaseModelInfo> models,
  ) async {
    var query = '';
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setDlg) {
            final q = query.trim().toLowerCase();
            final filtered = q.isEmpty
                ? models
                : models
                    .where(
                      (m) =>
                          m.name.toLowerCase().contains(q) ||
                          m.id.toLowerCase().contains(q),
                    )
                    .toList(growable: false);
            return CelstAlertDialog(
              material: GlassMaterial.modal,
              maxWidth: 420,
              scrollable: false,
              title: Text(
                '选择评分模型',
                style: IosText.headline(color: p.label),
              ),
              content: SizedBox(
                width: double.maxFinite,
                height: 360,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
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
                      onChanged: (v) => setDlg(() => query = v),
                    ),
                    const SizedBox(height: IosSpacing.s12),
                    Expanded(
                      child: filtered.isEmpty
                          ? Center(
                              child: Text(
                                '无匹配模型',
                                style:
                                    IosText.footnote(color: p.secondaryLabel),
                              ),
                            )
                          : ListView.separated(
                              physics: const BouncingScrollPhysics(),
                              itemCount: filtered.length,
                              separatorBuilder: (_, __) => Divider(
                                height: 0.5,
                                thickness: 0.5,
                                color: p.separator,
                              ),
                              itemBuilder: (_, idx) {
                                final m = filtered[idx];
                                final isSelected =
                                    _baseModels.isGradingModelSelected(m.id);
                                return InkWell(
                                  onTap: () {
                                    _toggleGradingModel(m.id);
                                    setDlg(() {});
                                  },
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: IosSpacing.s8,
                                      vertical: IosSpacing.s12,
                                    ),
                                    child: Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            m.name,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: IosText.subheadline(
                                              color: isSelected
                                                  ? p.accent
                                                  : p.label,
                                            ).copyWith(
                                              fontWeight: isSelected
                                                  ? FontWeight.w600
                                                  : FontWeight.w400,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(width: IosSpacing.s8),
                                        Icon(
                                          isSelected
                                              ? Icons.check_circle_rounded
                                              : Icons
                                                  .radio_button_unchecked_rounded,
                                          size: 20,
                                          color: isSelected
                                              ? p.accent
                                              : p.tertiaryLabel,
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
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('完成'),
                  isDefault: true,
                  onPressed: () => Navigator.of(ctx).pop(),
                ),
              ],
            );
          },
        );
      },
    );
  }

  Widget _buildSingleSelectSection({
    required CelstPalette p,
    required String header,
    required List<BaseModelInfo> models,
    required String selectedId,
    required Key Function(String id) rowKeyBuilder,
    required ValueChanged<String> onSelect,
  }) {
    if (models.length > 3) {
      final active = BaseModelCatalog.findById(selectedId, models) ?? models.first;
      final activeIdx = models.indexWhere((m) => m.id == active.id);
      return CelstGroupedList(
        header: header,
        children: [
          CelstGroupedRow(
            key: rowKeyBuilder(active.id),
            icon: _modelIcon(active),
            iconBg: _modelColor(p, active, activeIdx < 0 ? 0 : activeIdx),
            title: active.name,
            subtitle: active.subtitle,
            trailing: Icon(
              Icons.unfold_more_rounded,
              size: 20,
              color: p.secondaryLabel,
            ),
            onTap: () => unawaited(
              _showSingleModelPickerDialog(
                title: header.split('·').first.trim(),
                models: models,
                selectedId: active.id,
                onSelect: onSelect,
              ),
            ),
          ),
        ],
      );
    }
    return CelstGroupedList(
      header: header,
      children: [
        for (var i = 0; i < models.length; i++)
          CelstGroupedRow(
            key: rowKeyBuilder(models[i].id),
            icon: _modelIcon(models[i]),
            iconBg: _modelColor(p, models[i], i),
            title: models[i].name,
            subtitle: models[i].subtitle,
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (_visibleModelBadge(models[i]) != null) ...[
                  _buildModelBadge(p, models[i]),
                  const SizedBox(width: IosSpacing.s8),
                ],
                Icon(
                  selectedId == models[i].id
                      ? Icons.check_circle_rounded
                      : Icons.radio_button_unchecked_rounded,
                  size: 22,
                  color: selectedId == models[i].id
                      ? p.accent
                      : p.tertiaryLabel,
                ),
              ],
            ),
            onTap: () => onSelect(models[i].id),
          ),
      ],
    );
  }

  Widget _buildGradingSection(
    CelstPalette p,
    List<BaseModelInfo> models,
  ) {
    final selectedCount = _baseModels.gradingWeights.length;
    final selectedModels = [
      for (var i = 0; i < models.length; i++)
        if (_baseModels.isGradingModelSelected(models[i].id)) (i, models[i]),
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(
            IosSpacing.s16,
            0,
            IosSpacing.s16,
            IosSpacing.s8,
          ),
          child: Text(
            '评分模型（开放题评分） · 可多选',
            style: IosText.footnote(color: p.secondaryLabel)
                .copyWith(letterSpacing: 0.4),
          ),
        ),
        GlassSurface(
          material: GlassMaterial.regular,
          shape: CelstShape.squircle(
            IosRadius.md,
            side: BorderSide(color: p.borderSubtle, width: 0.6),
          ),
          backdrop: false,
          sheen: false,
          elevated: false,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              if (selectedCount >= 2) ...[
                Padding(
                  padding: const EdgeInsets.fromLTRB(
                    IosSpacing.s16,
                    IosSpacing.s12,
                    IosSpacing.s16,
                    IosSpacing.s12,
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        children: [
                          Text(
                            '评分占比预览',
                            style: IosText.caption1(color: p.secondaryLabel)
                                .copyWith(fontWeight: FontWeight.w600),
                          ),
                          const Spacer(),
                          MouseRegion(
                            cursor: SystemMouseCursors.click,
                            child: InkWell(
                              key: AdvancedSettingsPage.gradingEqualizeKey,
                              borderRadius:
                                  BorderRadius.circular(IosRadius.capsule),
                              onTap: _equalizeGradingWeights,
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: IosSpacing.s12,
                                  vertical: IosSpacing.s4,
                                ),
                                decoration: BoxDecoration(
                                  color: p.accentSoft,
                                  borderRadius:
                                      BorderRadius.circular(IosRadius.capsule),
                                ),
                                child: CelstOpticalText(
                                  '均分比例',
                                  style: IosText.caption1(color: p.accent)
                                      .copyWith(fontWeight: FontWeight.w600),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: IosSpacing.s8),
                      ClipRRect(
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                        child: SizedBox(
                          height: IosSpacing.s8,
                          child: Row(
                            children: [
                              for (var j = 0;
                                  j < selectedModels.length;
                                  j++) ...[
                                if (j > 0) const SizedBox(width: 2),
                                Expanded(
                                  flex: _baseModels
                                      .gradingPercentFor(selectedModels[j].$2.id)
                                      .clamp(1, 100),
                                  child: ColoredBox(
                                    color: _modelColor(
                                      p,
                                      selectedModels[j].$2,
                                      selectedModels[j].$1,
                                    ),
                                  ),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                Divider(height: 0.5, thickness: 0.5, color: p.separator),
              ],
              if (models.length > 3) ...[
                for (var j = 0; j < selectedModels.length; j++) ...[
                  _buildGradingModelItem(
                    p: p,
                    info: selectedModels[j].$2,
                    color: _modelColor(
                      p,
                      selectedModels[j].$2,
                      selectedModels[j].$1,
                    ),
                    selectedCount: selectedCount,
                  ),
                  Padding(
                    padding: const EdgeInsets.only(left: 52),
                    child: Divider(
                      height: 0.5,
                      thickness: 0.5,
                      color: p.separator,
                    ),
                  ),
                ],
                CelstGroupedRow(
                  icon: Icons.tune_rounded,
                  iconBg: p.accent,
                  title: '选择评分模型',
                  subtitle: '已选 $selectedCount 个模型',
                  trailing: Icon(
                    Icons.unfold_more_rounded,
                    size: 20,
                    color: p.secondaryLabel,
                  ),
                  onTap: () =>
                      unawaited(_showGradingModelsPickerDialog(models)),
                ),
              ] else
                for (var i = 0; i < models.length; i++) ...[
                  _buildGradingModelItem(
                    p: p,
                    info: models[i],
                    color: _modelColor(p, models[i], i),
                    selectedCount: selectedCount,
                  ),
                  if (i < models.length - 1)
                    Padding(
                      padding: const EdgeInsets.only(left: 52),
                      child: Divider(
                        height: 0.5,
                        thickness: 0.5,
                        color: p.separator,
                      ),
                    ),
                ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildGradingModelItem({
    required CelstPalette p,
    required BaseModelInfo info,
    required Color color,
    required int selectedCount,
  }) {
    final isSelected = _baseModels.isGradingModelSelected(info.id);
    final pct = _baseModels.gradingPercentFor(info.id);
    final maxPct = (100 - (selectedCount - 1)).clamp(1, 99).toDouble();
    final divisions = (100 - selectedCount).clamp(1, 99);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        MouseRegion(
          cursor: SystemMouseCursors.click,
          child: InkWell(
            key: AdvancedSettingsPage.gradingModelRowKey(info.id),
            onTap: () => _toggleGradingModel(info.id),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 56),
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: IosSpacing.s16,
                  vertical: IosSpacing.s12,
                ),
                child: Row(
                  children: [
                    Icon(
                      isSelected
                          ? Icons.check_circle_rounded
                          : Icons.radio_button_unchecked_rounded,
                      size: 22,
                      color: isSelected ? color : p.tertiaryLabel,
                    ),
                    const SizedBox(width: IosSpacing.s12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Row(
                            children: [
                              Flexible(
                                child: Text(
                                  info.name,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: IosText.subheadline(color: p.label)
                                      .copyWith(fontWeight: FontWeight.w600),
                                ),
                              ),
                              if (_visibleModelBadge(info) != null) ...[
                                const SizedBox(width: IosSpacing.s8),
                                _buildModelBadge(p, info),
                              ],
                            ],
                          ),
                          if (info.subtitle.isNotEmpty) ...[
                            const SizedBox(height: 2),
                            Text(
                              info.subtitle,
                              style: IosText.footnote(color: p.secondaryLabel),
                            ),
                          ],
                        ],
                      ),
                    ),
                    const SizedBox(width: IosSpacing.s8),
                    CelstPillBadge(
                      label: isSelected ? '$pct%' : '未启用',
                      color: isSelected ? color : p.secondaryLabel,
                      backgroundColor: isSelected
                          ? color.withValues(alpha: p.isDark ? 0.22 : 0.12)
                          : p.tertiaryFill,
                      fontSize: 12,
                      padding: const EdgeInsets.symmetric(
                        horizontal: IosSpacing.s8,
                        vertical: IosSpacing.s4,
                      ),
                      tabular: true,
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
        if (isSelected && selectedCount >= 2)
          Padding(
            padding: const EdgeInsets.fromLTRB(
              48,
              0,
              IosSpacing.s16,
              IosSpacing.s12,
            ),
            child: SliderTheme(
              data: SliderTheme.of(context).copyWith(
                activeTrackColor: color,
                overlayColor: color.withValues(alpha: 0.12),
              ),
              child: Slider(
                key: AdvancedSettingsPage.gradingSliderKey(info.id),
                min: 1.0,
                max: maxPct,
                divisions: divisions,
                value: pct.toDouble().clamp(1.0, maxPct),
                onChanged: (val) {
                  setState(() {
                    _baseModels =
                        _baseModels.setGradingWeight(info.id, val.round());
                  });
                },
                onChangeEnd: (_) => unawaited(_baseModels.save()),
              ),
            ),
          ),
      ],
    );
  }

  Future<void> _save() async {
    if (_useCustom) {
      final url = _baseUrlCtrl.text.trim();
      if (!url.startsWith('https://')) {
        CelstToast.show(context, '自定义接口地址必须以 https:// 开头');
        return;
      }
      if (_apiKeyCtrl.text.trim().isEmpty) {
        CelstToast.show(context, '启用自定义模型前，请填写 API Key');
        return;
      }
    }
    setState(() => _saving = true);
    final mergedCustom = <String>[
      ..._selectedCustomModels,
      if (_modelCtrl.text.trim().isNotEmpty &&
          !_selectedCustomModels.contains(_modelCtrl.text.trim()))
        _modelCtrl.text.trim(),
    ];
    final validIds = _useCustom
        ? mergedCustom.map(BaseModelCatalog.customModelId).toSet()
        : const <String>{};
    final updatedBase = _baseModels
        .setSelectedCustomModels(mergedCustom)
        .pruneUnavailableCustomModels(validIds);
    final cfg = AssistantCustomLlm(
      enabled: _useCustom,
      protocol: _customProtocol,
      baseUrl: _baseUrlCtrl.text.trim(),
      apiKey: _apiKeyCtrl.text.trim(),
      model: _modelCtrl.text.trim(),
    );
    await cfg.save();
    await updatedBase.save();
    if (!mounted) return;
    setState(() {
      _selectedCustomModels = List<String>.from(mergedCustom);
      _baseModels = updatedBase;
      _saving = false;
    });
    final assistantName = BaseModelCatalog.displayNameFor(
      updatedBase.assistantModelId,
      BaseModelCatalog.mergeWithCustomModels(
        _catalog,
        customEnabled: _useCustom,
        protocol: _customProtocol,
        customModels: mergedCustom,
      ),
    );
    CelstToast.show(context, '已保存底层模型配置（助手：$assistantName）');
  }

  Future<void> _resetDefault() async {
    await const AssistantCustomLlm().save();
    final defaults = await BaseModelSettings.reset();
    if (!mounted) return;
    setState(() {
      _baseModels = defaults;
      _useCustom = false;
      _customApiExpanded = false;
      _customProtocol = 'openai';
      _selectedCustomModels = const [];
      _lastFetchedCustomModels = const [];
      _fetchModelsError = null;
      _baseUrlCtrl.clear();
      _apiKeyCtrl.clear();
      _modelCtrl.clear();
    });
    CelstToast.show(context, '已恢复默认 Spark-X2.6-4B 模型配置');
  }

  Widget _buildCustomApiSection(CelstPalette p, String activeSubtitle) {
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final animDuration =
        disableAnim ? Duration.zero : const Duration(milliseconds: 220);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(
            IosSpacing.s16,
            0,
            IosSpacing.s16,
            IosSpacing.s8,
          ),
          child: Row(
            children: [
              Text(
                '自定义大模型接口',
                style: IosText.footnote(color: p.secondaryLabel)
                    .copyWith(letterSpacing: 0.4),
              ),
              const Spacer(),
              if (_useCustom)
                MouseRegion(
                  cursor: SystemMouseCursors.click,
                  child: InkWell(
                    key: AdvancedSettingsPage.customApiExpandToggleKey,
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    splashFactory: NoSplash.splashFactory,
                    highlightColor: Colors.transparent,
                    onTap: () {
                      triggerIosHaptic(selection: true);
                      setState(
                        () => _customApiExpanded = !_customApiExpanded,
                      );
                    },
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: IosSpacing.s12,
                        vertical: IosSpacing.s4,
                      ),
                      decoration: BoxDecoration(
                        color: p.accentSoft,
                        borderRadius:
                            BorderRadius.circular(IosRadius.capsule),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          CelstOpticalText(
                            _customApiExpanded ? '收起配置' : '展开配置',
                            style: IosText.caption1(color: p.accent)
                                .copyWith(fontWeight: FontWeight.w600),
                          ),
                          const SizedBox(width: 2),
                          AnimatedRotation(
                            turns: _customApiExpanded ? 0.5 : 0.0,
                            duration: animDuration,
                            curve: Curves.easeOutCubic,
                            child: Icon(
                              Icons.keyboard_arrow_down_rounded,
                              size: 16,
                              color: p.accent,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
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
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              CelstGroupedRow(
                icon: Icons.smart_toy_rounded,
                iconBg: p.indigo,
                title: '使用自定义大模型 API',
                subtitle: activeSubtitle,
                trailing: Switch.adaptive(
                  key: AdvancedSettingsPage.customApiSwitchKey,
                  value: _useCustom,
                  onChanged: _setUseCustom,
                ),
                onTap: () {
                  if (_useCustom) {
                    triggerIosHaptic(selection: true);
                    setState(() => _customApiExpanded = !_customApiExpanded);
                  } else {
                    _setUseCustom(true);
                  }
                },
              ),
              AnimatedSize(
                duration: animDuration,
                curve: Curves.easeOutCubic,
                alignment: Alignment.topCenter,
                child: (_useCustom && _customApiExpanded)
                    ? _buildCustomApiFormBody(p)
                    : const SizedBox.shrink(),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildCustomApiFormBody(CelstPalette p) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Divider(height: 0.5, thickness: 0.5, color: p.separator),
        Padding(
          padding: const EdgeInsets.all(IosSpacing.s16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '接口规范',
                style: IosText.caption1(color: p.secondaryLabel),
              ),
              const SizedBox(height: IosSpacing.s8),
              CelstSegmentedControl<String>(
                segments: const [
                  CelstSegment(value: 'openai', label: 'OpenAI'),
                  CelstSegment(value: 'anthropic', label: 'Anthropic'),
                  CelstSegment(value: 'gemini', label: 'Gemini'),
                ],
                value: _customProtocol,
                onChanged: (v) {
                  triggerIosHaptic(selection: true);
                  setState(() => _customProtocol = v);
                },
              ),
              const SizedBox(height: IosSpacing.s12),
              TextField(
                controller: _baseUrlCtrl,
                keyboardType: TextInputType.url,
                autocorrect: false,
                style: IosText.subheadline(color: p.label),
                onChanged: (_) => setState(() {}),
                decoration: celstGlassInputDecoration(
                  p,
                  labelText: '接口地址 (Base URL)',
                  hintText: _customProtocol == 'anthropic'
                      ? 'https://api.anthropic.com/v1'
                      : (_customProtocol == 'gemini'
                          ? 'https://generativelanguage.googleapis.com/v1beta'
                          : 'https://api.example.com/v1'),
                ),
              ),
              const SizedBox(height: IosSpacing.s12),
              TextField(
                controller: _apiKeyCtrl,
                obscureText: _obscureKey,
                autocorrect: false,
                enableSuggestions: false,
                style: IosText.subheadline(color: p.label),
                onChanged: (_) => setState(() {}),
                decoration: celstGlassInputDecoration(
                  p,
                  labelText: 'API Key',
                  hintText: 'sk-…',
                  suffixIcon: IconButton(
                    onPressed: () => setState(() => _obscureKey = !_obscureKey),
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
              const SizedBox(height: IosSpacing.s12),
              SizedBox(
                height: IosSpacing.s44,
                child: GlassButton(
                  key: AdvancedSettingsPage.customApiFetchButtonKey,
                  variant: GlassButtonVariant.glass,
                  onPressed: _fetchingModels ? null : _fetchCustomModels,
                  child: CelstOpticalText(
                    _fetchingModels ? '拉取模型中...' : '自动拉取模型列表',
                  ),
                ),
              ),
              if (_lastFetchedCustomModels.isNotEmpty) ...[
                const SizedBox(height: IosSpacing.s8),
                SizedBox(
                  height: IosSpacing.s44,
                  child: GlassButton(
                    key: AdvancedSettingsPage.customApiRepickButtonKey,
                    variant: GlassButtonVariant.glass,
                    onPressed: () => unawaited(
                      _openFetchedModelsPicker(_lastFetchedCustomModels),
                    ),
                    child: CelstOpticalText(
                      '选择已拉取模型（已选 ${_selectedCustomModels.length} / ${_lastFetchedCustomModels.length}）',
                    ),
                  ),
                ),
              ],
              if (_fetchModelsError != null) ...[
                const SizedBox(height: IosSpacing.s8),
                Text(
                  _fetchModelsError!,
                  style: IosText.caption1(color: p.red),
                ),
              ],
              const SizedBox(height: IosSpacing.s12),
              TextField(
                controller: _modelCtrl,
                autocorrect: false,
                style: IosText.subheadline(color: p.label),
                onChanged: (_) => setState(() {}),
                decoration: celstGlassInputDecoration(
                  p,
                  labelText: '当前默认模型名称 (Model)',
                  hintText: '例如 deepseek-chat / gpt-4o-mini',
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final customReady = _useCustom &&
        _baseUrlCtrl.text.trim().startsWith('https://') &&
        _apiKeyCtrl.text.trim().isNotEmpty;
    final customList = <String>[
      ..._selectedCustomModels,
      if (_modelCtrl.text.trim().isNotEmpty &&
          !_selectedCustomModels.contains(_modelCtrl.text.trim()))
        _modelCtrl.text.trim(),
    ];
    final effectiveCatalog = BaseModelCatalog.mergeWithCustomModels(
      _catalog,
      customEnabled: customReady,
      protocol: _customProtocol,
      customModels: customList,
    );
    final paperModels = BaseModelCatalog.forCapability(
      AiCapability.paperGeneration,
      effectiveCatalog,
    );
    final gradingModels = BaseModelCatalog.forCapability(
      AiCapability.openGrading,
      effectiveCatalog,
    );
    final assistantModels = BaseModelCatalog.forCapability(
      AiCapability.assistant,
      effectiveCatalog,
    );
    final assistantLabel = BaseModelCatalog.displayNameFor(
      _baseModels.assistantModelId,
      effectiveCatalog,
    );
    final activeSubtitle = _useCustom
        ? (customList.isNotEmpty
            ? '${_customProtocol.toUpperCase()} · 已选 ${customList.length} 个模型'
            : '自定义 ${_customProtocol.toUpperCase()} 接口')
        : assistantLabel;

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
                    padding: const EdgeInsets.fromLTRB(
                      IosSpacing.s16,
                      IosSpacing.s16,
                      IosSpacing.s16,
                      36,
                    ),
                    child: Center(
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxWidth: 640),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            if (_isAndroidPlatform)
                              AnimatedBuilder(
                                animation: _updateManager,
                                builder: (context, _) {
                                  if (!_showAndroidShizuku) {
                                    return const SizedBox.shrink();
                                  }
                                  return Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.stretch,
                                    children: [
                                      CelstGroupedList(
                                        header: '软件更新',
                                        children: [
                                          CelstGroupedRow(
                                            icon: Icons.security_rounded,
                                            iconBg: p.indigo,
                                            title: 'Shizuku 自动更新',
                                            subtitle: _updateManager
                                                .shizukuStatusSubtitle(),
                                            showChevron: false,
                                            trailing: Switch.adaptive(
                                              key: AdvancedSettingsPage
                                                  .shizukuSwitchKey,
                                              value:
                                                  _updateManager.shizukuEnabled,
                                              onChanged: _toggleShizuku,
                                            ),
                                            onTap: () => _toggleShizuku(
                                              !_updateManager.shizukuEnabled,
                                            ),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: IosSpacing.s24),
                                    ],
                                  );
                                },
                              ),
                            if (_showCfAccel) ...[
                              AnimatedBuilder(
                                animation: _cfAccel,
                                builder: (context, _) => CelstGroupedList(
                                  header: '网络加速',
                                  children: [
                                    CelstGroupedRow(
                                      icon: Icons.bolt_rounded,
                                      iconBg: p.green,
                                      title: 'CF 优选 IP 加速',
                                      subtitle: _cfAccel.statusSubtitle(),
                                      showChevron: false,
                                      trailing: Switch.adaptive(
                                        key: AdvancedSettingsPage
                                            .cfAccelSwitchKey,
                                        value: _cfAccel.enabled,
                                        onChanged: _toggleCfAccel,
                                      ),
                                      onTap: () =>
                                          _toggleCfAccel(!_cfAccel.enabled),
                                    ),
                                    if (_cfAccel.enabled) ...[
                                      CelstGroupedRow(
                                        key: AdvancedSettingsPage
                                            .cfAccelProbeKey,
                                        icon: Icons.speed_rounded,
                                        iconBg: p.accent,
                                        title: _cfAccel.probing
                                            ? '正在优选节点…'
                                            : '重新测速优选',
                                        showChevron: !_cfAccel.probing,
                                        trailing: _cfAccel.probing
                                            ? const SizedBox(
                                                width: 18,
                                                height: 18,
                                                child:
                                                    CircularProgressIndicator(
                                                  strokeWidth: 2,
                                                ),
                                              )
                                            : null,
                                        onTap: _cfAccel.probing
                                            ? null
                                            : _runCfProbe,
                                      ),
                                      CelstGroupedRow(
                                        key: AdvancedSettingsPage
                                            .cfAccelCustomIpKey,
                                        icon: Icons.dns_rounded,
                                        iconBg: p.teal,
                                        title: '自定义优选 IP',
                                        subtitle: _cfAccel.customIp.isEmpty
                                            ? '自动选择'
                                            : _cfAccel.customIp,
                                        showChevron: true,
                                        onTap: _editCfCustomIp,
                                      ),
                                    ],
                                  ],
                                ),
                              ),
                              const SizedBox(height: IosSpacing.s24),
                            ],
                            Padding(
                              padding: const EdgeInsets.fromLTRB(
                                IosSpacing.s4,
                                0,
                                IosSpacing.s4,
                                IosSpacing.s12,
                              ),
                              child: Row(
                                children: [
                                  Icon(
                                    Icons.layers_rounded,
                                    size: 20,
                                    color: p.accent,
                                  ),
                                  const SizedBox(width: IosSpacing.s8),
                                  Text(
                                    '底层模型',
                                    style: IosText.headline(color: p.label),
                                  ),
                                ],
                              ),
                            ),
                            _buildSingleSelectSection(
                              p: p,
                              header: '生卷模型 · 单选',
                              models: paperModels,
                              selectedId: _baseModels.paperModelId,
                              rowKeyBuilder:
                                  AdvancedSettingsPage.paperModelRowKey,
                              onSelect: _selectPaperModel,
                            ),
                            const SizedBox(height: IosSpacing.s20),
                            _buildGradingSection(p, gradingModels),
                            const SizedBox(height: IosSpacing.s20),
                            _buildSingleSelectSection(
                              p: p,
                              header: '助手底层模型 · 单选',
                              models: assistantModels,
                              selectedId: _baseModels.assistantModelId,
                              rowKeyBuilder:
                                  AdvancedSettingsPage.assistantModelRowKey,
                              onSelect: _selectAssistantModel,
                            ),
                            const SizedBox(height: IosSpacing.s24),
                            _buildCustomApiSection(p, activeSubtitle),
                            const SizedBox(height: IosSpacing.s16),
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
                            const SizedBox(height: IosSpacing.s12),
                            Center(
                              child: GlassButton(
                                variant: GlassButtonVariant.plain,
                                onPressed: _resetDefault,
                                child: const CelstOpticalText('恢复默认模型配置'),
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
  final TextEditingController _applyCtrl = TextEditingController();
  InviteSummary? _summary;
  bool _loading = true;
  bool _applying = false;
  String? _error;

  @override
  void dispose() {
    _applyCtrl.dispose();
    super.dispose();
  }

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
    CelstToast.show(context, '已复制邀请码：$code');
  }

  Future<void> _applyInvite() async {
    final code = _applyCtrl.text.trim();
    if (code.isEmpty) {
      CelstToast.show(context, '请输入邀请码');
      return;
    }
    setState(() => _applying = true);
    try {
      final updated = await widget.authController.applyInviteCode(code);
      if (!mounted) return;
      _applyCtrl.clear();
      setState(() {
        _summary = updated;
        _applying = false;
      });
      CelstToast.show(context, '邀请码生效，双方 7 天 Premium 兑换券已发送至绑定邮箱');
    } catch (e) {
      if (!mounted) return;
      setState(() => _applying = false);
      CelstToast.show(context, e.toString().replaceFirst('Exception: ', ''));
    }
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
                                                    '已使用 ${summary.invitedCount} / ${summary.maxUses} 次',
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
                                        if (summary.canApplyInvite) ...[
                                          const SizedBox(height: 18),
                                          Divider(height: 1, thickness: 0.5, color: p.separator),
                                          const SizedBox(height: 14),
                                          Row(
                                            children: [
                                              Expanded(
                                                child: TextField(
                                                  controller: _applyCtrl,
                                                  textCapitalization: TextCapitalization.characters,
                                                  decoration: celstGlassInputDecoration(
                                                    p,
                                                    hintText: '输入好友邀请码',
                                                  ),
                                                ),
                                              ),
                                              const SizedBox(width: 8),
                                              SizedBox(
                                                height: IosSpacing.s44,
                                                child: GlassButton(
                                                  variant: GlassButtonVariant.glass,
                                                  onPressed: _applying ? null : _applyInvite,
                                                  child: Text(_applying ? '提交中' : '使用'),
                                                ),
                                              ),
                                            ],
                                          ),
                                        ],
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

class InAppBrowserSettingsPage extends StatefulWidget {
  final bool isWeb;

  const InAppBrowserSettingsPage({
    super.key,
    this.isWeb = kIsWeb,
  });

  @override
  State<InAppBrowserSettingsPage> createState() =>
      _InAppBrowserSettingsPageState();
}

class _InAppBrowserSettingsPageState extends State<InAppBrowserSettingsPage> {
  final InAppBrowserStore _store = InAppBrowserStore.instance;

  @override
  void initState() {
    super.initState();
    if (widget.isWeb) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        final nav = Navigator.maybeOf(context);
        if (nav != null && nav.canPop()) {
          nav.pop();
        }
      });
      return;
    }
    unawaited(_store.ensureLoaded());
  }

  String _retentionLabel(String code) => switch (code) {
        '15m' => '保留 15 分钟',
        '1h' => '保留 1 小时',
        '1d' => '保留 1 天',
        '7d' => '保留 1 周',
        _ => '保存全部',
      };

  Future<void> _showClearSheet(BuildContext context) async {
    final p = CelstColors.of(context);
    final chosen = await showCelstSheet<String>(
      context: context,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '清除浏览数据',
              textAlign: TextAlign.center,
              style: IosText.headline(color: p.label),
            ),
            const SizedBox(height: 12),
            CelstGroupedList(
              children: [
                CelstGroupedRow(
                  icon: Icons.schedule_rounded,
                  iconBg: p.accent,
                  title: '过去 15 分钟',
                  onTap: () => Navigator.of(ctx).pop('15m'),
                ),
                CelstGroupedRow(
                  icon: Icons.timelapse_rounded,
                  iconBg: p.accent,
                  title: '过去 1 小时',
                  onTap: () => Navigator.of(ctx).pop('1h'),
                ),
                CelstGroupedRow(
                  icon: Icons.today_rounded,
                  iconBg: p.orange,
                  title: '过去 1 天',
                  onTap: () => Navigator.of(ctx).pop('1d'),
                ),
                CelstGroupedRow(
                  icon: Icons.date_range_rounded,
                  iconBg: p.orange,
                  title: '过去 1 周',
                  onTap: () => Navigator.of(ctx).pop('7d'),
                ),
                CelstGroupedRow(
                  icon: Icons.delete_forever_rounded,
                  iconBg: p.red,
                  title: '全部数据',
                  titleColor: p.redText,
                  onTap: () => Navigator.of(ctx).pop('all'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
    if (chosen == null || !mounted) return;
    final dur = switch (chosen) {
      '15m' => const Duration(minutes: 15),
      '1h' => const Duration(hours: 1),
      '1d' => const Duration(days: 1),
      '7d' => const Duration(days: 7),
      _ => null,
    };
    await _store.clearDataSince(dur);
    if (!mounted) return;
    CelstToast.show(context, '已清除浏览数据');
  }

  Future<void> _showRetentionSheet(BuildContext context) async {
    final p = CelstColors.of(context);
    final options = const <(String, String)>[
      ('all', '保存全部'),
      ('7d', '保留 1 周'),
      ('1d', '保留 1 天'),
      ('1h', '保留 1 小时'),
      ('15m', '保留 15 分钟'),
    ];
    final chosen = await showCelstSheet<String>(
      context: context,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '数据保存策略',
              textAlign: TextAlign.center,
              style: IosText.headline(color: p.label),
            ),
            const SizedBox(height: 12),
            CelstGroupedList(
              children: [
                for (final opt in options)
                  CelstGroupedRow(
                    icon: _store.retentionPolicy == opt.$1
                        ? Icons.check_circle_rounded
                        : Icons.circle_outlined,
                    iconBg: _store.retentionPolicy == opt.$1 ? p.accent : p.fill,
                    title: opt.$2,
                    onTap: () => Navigator.of(ctx).pop(opt.$1),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
    if (chosen == null) return;
    await _store.setRetentionPolicy(chosen);
  }

  @override
  Widget build(BuildContext context) {
    if (widget.isWeb) return const SizedBox.shrink();
    final p = CelstColors.of(context);
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '内置浏览器'),
          Expanded(
            child: AnimatedBuilder(
              animation: _store,
              builder: (context, _) => SingleChildScrollView(
                physics: const BouncingScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
                child: Center(
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 640),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        CelstGroupedList(
                          header: '浏览',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.open_in_browser_rounded,
                              iconBg: p.accent,
                              title: '打开内置浏览器',
                              showChevron: true,
                              onTap: () => Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => const InAppBrowserScreen(
                                    initialUrl: 'https://cn.bing.com',
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 18),
                        CelstGroupedList(
                          header: '隐私与存储',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.history_rounded,
                              iconBg: p.teal,
                              title: '数据保存策略',
                              trailing: Text(
                                _retentionLabel(_store.retentionPolicy),
                                style: IosText.subheadline(color: p.secondaryLabel),
                              ),
                              showChevron: true,
                              onTap: () => _showRetentionSheet(context),
                            ),
                            CelstGroupedRow(
                              icon: Icons.cleaning_services_rounded,
                              iconBg: p.red,
                              title: '清除浏览数据',
                              trailing: Text(
                                '${_store.history.length} 条记录',
                                style: IosText.subheadline(color: p.secondaryLabel)
                                    .copyWith(fontFeatures: IosText.tabular),
                              ),
                              showChevron: true,
                              onTap: () => _showClearSheet(context),
                            ),
                          ],
                        ),
                      ],
                    ),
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

class _DangerZonePage extends StatelessWidget {
  final VoidCallback onDeleteAccount;

  const _DangerZonePage({required this.onDeleteAccount});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '危险操作'),
          Expanded(
            child: SingleChildScrollView(
              physics: const BouncingScrollPhysics(),
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 36),
              child: Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 640),
                  child: CelstGroupedList(
                    header: '危险操作',
                    children: [
                      CelstGroupedRow(
                        icon: Icons.person_off_rounded,
                        iconBg: p.red,
                        title: '注销账号',
                        showChevron: true,
                        onTap: onDeleteAccount,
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
