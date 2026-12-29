import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/app_version.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/update/app_update_manager.dart';
import '../../core/update/app_update_types.dart';
import '../../core/update/update_channel_store.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/app_update_dialog.dart';
import 'in_app_browser_screen.dart';

/// Client-only About & Update screen styled with modern iOS Liquid Glass.
///
/// Web builds never display version numbers or update checks; the entry in
/// [AccountTabView] is hidden when `kIsWeb` is true, and this screen also
/// guards version/update sections behind `!_isWeb`.
class AboutScreen extends StatefulWidget {
  static const Key checkUpdateRowKey = ValueKey('about-check-update-row');
  static const Key updateChannelRowKey = ValueKey('about-update-channel-row');
  static const Key versionBadgeKey = ValueKey('about-version-badge');
  static const Key autoUpdateSwitchKey = ValueKey('about-auto-update-switch');
  static const Key shizukuSwitchKey = ValueKey('about-shizuku-switch');

  final AuthController authController;
  final AppUpdateManager? updateManager;
  final bool? isWebOverride;
  final bool? isAndroidOverride;
  final String currentVersion;
  final int currentBuildNumber;
  final String currentBuildId;
  final String releaseChannel;
  final String? initialUpdateChannel;
  final Future<bool> Function(String url)? urlOpener;

  const AboutScreen({
    super.key,
    required this.authController,
    this.updateManager,
    this.isWebOverride,
    this.isAndroidOverride,
    this.currentVersion = kAppVersion,
    this.currentBuildNumber = kAppBuildNumber,
    this.currentBuildId = kAppBuildId,
    this.releaseChannel = kAppReleaseChannel,
    this.initialUpdateChannel,
    this.urlOpener,
  });

  @override
  State<AboutScreen> createState() => _AboutScreenState();
}

class _AboutScreenState extends State<AboutScreen> {
  static const String _officialSiteUrl = 'https://opencelst.cv';
  static const String _changelogUrl = 'https://opencelst.cv/changelog';
  static const String _licenseUrl = 'https://opencelst.cv/license';

  late String _updateChannel;
  bool _checking = false;
  bool _checkedOnce = false;
  bool _updateAvailable = false;
  AppReleaseInfo? _latest;
  String? _errorMessage;

  bool get _isWeb => widget.isWebOverride ?? kIsWeb;

  AppUpdateManager get _manager =>
      widget.updateManager ?? AppUpdateManager.shared;

  bool get _isAndroid =>
      !_isWeb && (widget.isAndroidOverride ?? _manager.isAndroid);

  bool get _isPreviewBuild {
    if (normalizeReleaseChannel(widget.releaseChannel) ==
        kReleaseChannelPreview) {
      return true;
    }
    if (parseBuildId(widget.currentBuildId)?.isPreview ?? false) {
      return true;
    }
    return widget.currentVersion.toLowerCase().contains('-alpha');
  }

  bool get _isPreviewChannel => _updateChannel == kReleaseChannelPreview;

  String get _currentLabel => formatAppVersionLabel(
        version: widget.currentVersion,
      );

  @override
  void initState() {
    super.initState();
    _updateChannel = normalizeReleaseChannel(
      widget.initialUpdateChannel ?? widget.releaseChannel,
    );
    if (!_isWeb && widget.initialUpdateChannel == null) {
      _loadUpdateChannel();
    }
    if (!_isWeb && !_manager.initialized) {
      _manager.initialize();
    } else if (_isAndroid) {
      _manager.refreshShizukuStatus();
    }
  }

  Future<void> _loadUpdateChannel() async {
    final saved = await AppUpdateChannelStore.load(
      defaultChannel: widget.releaseChannel,
    );
    if (!mounted || saved == _updateChannel) return;
    setState(() {
      _updateChannel = saved;
    });
  }

  Future<void> _openOrCopyUrl(String url, {String? title}) async {
    final opener = widget.urlOpener;
    if (opener != null) {
      var opened = false;
      try {
        opened = await opener(url);
      } catch (_) {
        opened = false;
      }
      if (!opened) {
        try {
          await Clipboard.setData(ClipboardData(text: url));
        } catch (_) {}
        CelstToast.show(context, '已复制链接，请在浏览器中打开：$url');
      }
      return;
    }
    await openInAppBrowser(
      context,
      url,
      title: title,
      isWebOverride: _isWeb,
    );
  }

  Future<void> _copyUrl(String url) async {
    try {
      await Clipboard.setData(ClipboardData(text: url));
      CelstToast.show(context, '已复制下载链接');
    } catch (_) {
      CelstToast.show(context, '复制失败，请稍后重试');
    }
  }

  Future<void> _showUpdateDialog(AppReleaseInfo info) async {
    await _manager.setCandidateRelease(info);
    if (!mounted) return;
    await showAppUpdateDialog(
      context,
      manager: _manager,
      onOpenExternalUrl: (url) => _openOrCopyUrl(url),
      onCopyUrl: (url) => _copyUrl(url),
    );
  }

  Future<void> _toggleShizuku(bool enabled) async {
    final status = await _manager.setShizukuEnabled(enabled);
    if (!mounted) return;
    if (!enabled) {
      CelstToast.show(context, '已关闭 Shizuku 静默安装，将使用系统安装器');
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
        CelstToast.show(context, '已开启开关；未检测到 Shizuku，更新时将自动回退系统安装器');
        break;
    }
  }

  Future<void> _confirmSwitchChannel() async {
    if (_checking || _isWeb) return;
    final nextChannel = _isPreviewChannel
        ? kReleaseChannelStable
        : kReleaseChannelPreview;
    final toPreview = nextChannel == kReleaseChannelPreview;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text(
            toPreview ? '切换至 Alpha 版通道' : '切换至稳定版通道',
            style: IosText.headline(color: p.label),
          ),
          content: Text(
            toPreview
                ? '切换后将仅获取 Alpha 测试与维护更新，并立即检查是否有可用更新。'
                : '切换后将仅获取稳定版更新，并立即检查是否有可用更新。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('确认切换'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (confirmed != true || !mounted) return;
    setState(() {
      _updateChannel = nextChannel;
      _checkedOnce = false;
      _updateAvailable = false;
      _latest = null;
      _errorMessage = null;
    });
    await AppUpdateChannelStore.save(nextChannel);
    if (!mounted) return;
    await _checkForUpdates(
      channelOverride: nextChannel,
      fromChannelSwitch: true,
    );
  }

  Future<void> _checkForUpdates({
    String? channelOverride,
    bool fromChannelSwitch = false,
  }) async {
    if (_checking || _isWeb) return;
    final targetChannel = normalizeReleaseChannel(
      channelOverride ?? _updateChannel,
    );
    setState(() {
      _checking = true;
      _errorMessage = null;
    });

    try {
      final info = await widget.authController.checkLatestRelease(
        channel: targetChannel,
        force: true,
      );
      if (info.name.isNotEmpty) {
        await GlyphGuard.ensure(info.name);
      }
      final newer = info.matchesChannel(targetChannel) &&
          hasNewerVersion(
            currentVersion: widget.currentVersion,
            currentBuild: widget.currentBuildNumber,
            latestVersion: info.version,
            latestBuild: info.buildNumber,
            currentBuildId: widget.currentBuildId,
            latestBuildId: info.buildId,
          );
      if (!mounted) return;
      setState(() {
        _checking = false;
        _checkedOnce = true;
        _latest = info;
        _updateAvailable = newer;
        _errorMessage = null;
      });
      if (newer) {
        await _showUpdateDialog(info);
      } else {
        CelstToast.show(
          context,
          fromChannelSwitch
              ? '已切换至${releaseChannelDisplayName(targetChannel)}通道，当前已是最新版本'
              : '当前已是最新版本',
        );
      }
    } on AuthApiException catch (e) {
      await GlyphGuard.ensure(e.message);
      if (!mounted) return;
      setState(() {
        _checking = false;
        _errorMessage = e.message;
      });
      CelstToast.show(context, e.message);
    } catch (_) {
      if (!mounted) return;
      const fallback = '检查更新失败，请稍后重试';
      setState(() {
        _checking = false;
        _errorMessage = fallback;
      });
      CelstToast.show(context, fallback);
    }
  }

  Widget? _updateRowTrailing(CelstPalette p) {
    if (_checking) {
      return SizedBox(
        width: 18,
        height: 18,
        child: CircularProgressIndicator(
          strokeWidth: 2,
          color: p.accent,
        ),
      );
    }
    if (_updateAvailable && _latest != null) {
      return _StatusPill(
        label: '有新版本',
        bg: p.orangeBg,
        border: p.orangeBorder,
        fg: p.orangeText,
      );
    }
    if (_checkedOnce && _errorMessage == null) {
      return _StatusPill(
        label: '已是最新',
        bg: p.greenBg,
        border: p.greenBorder,
        fg: p.greenText,
      );
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final showChevron = !_checking &&
        !_updateAvailable &&
        !(_checkedOnce && _errorMessage == null);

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
        title: Text('关于 OpenCELST', style: IosText.headline(color: p.label)),
        centerTitle: true,
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(0.5),
          child: Divider(
            height: 0.5,
            thickness: 0.5,
            color: p.separator,
          ),
        ),
      ),
      body: SafeArea(
        top: false,
        child: ScrollConfiguration(
          behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(
              IosSpacing.s16,
              IosSpacing.s16,
              IosSpacing.s16,
              IosSpacing.s32,
            ),
            child: Align(
              alignment: Alignment.topCenter,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 640),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(
                        IosRadius.lg,
                        side: BorderSide(color: p.borderSubtle, width: 0.6),
                      ),
                      backdrop: false,
                      sheen: true,
                      elevated: false,
                      padding: const EdgeInsets.all(IosSpacing.s24),
                      child: Column(
                        children: [
                          Container(
                            width: 72,
                            height: 72,
                            alignment: Alignment.center,
                            decoration: CelstShape.squircleDecoration(
                              radius: IosRadius.md,
                              color: p.secondaryGroupedBg,
                              side: BorderSide(
                                color: p.borderSubtle,
                                width: 0.6,
                              ),
                            ),
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(IosRadius.sm),
                              child: Image.asset(
                                'assets/brand/logo.png',
                                width: 56,
                                height: 56,
                                fit: BoxFit.contain,
                                errorBuilder: (ctx, error, stackTrace) => Icon(
                                  Icons.school_rounded,
                                  size: 34,
                                  color: p.accent,
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(height: IosSpacing.s16),
                          Text(
                            'OpenCELST',
                            style: IosText.title2(color: p.label),
                          ),
                          if (!_isWeb) ...[
                            const SizedBox(height: IosSpacing.s12),
                            Wrap(
                              spacing: IosSpacing.s8,
                              runSpacing: IosSpacing.s8,
                              alignment: WrapAlignment.center,
                              children: [
                                Container(
                                  key: AboutScreen.versionBadgeKey,
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 10,
                                    vertical: 4,
                                  ),
                                  decoration: BoxDecoration(
                                    color: p.accentSoft,
                                    borderRadius: BorderRadius.circular(
                                      IosRadius.capsule,
                                    ),
                                    border: Border.all(
                                      color: p.accentBorder,
                                      width: 0.6,
                                    ),
                                  ),
                                  child: Text(
                                    _currentLabel,
                                    style: IosText.caption1(color: p.accent)
                                        .copyWith(
                                      fontWeight: FontWeight.w600,
                                      fontFeatures: IosText.tabular,
                                    ),
                                  ),
                                ),
                                if (_isPreviewBuild)
                                  _StatusPill(
                                    label: 'Alpha 版',
                                    bg: p.orangeBg,
                                    border: p.orangeBorder,
                                    fg: p.orangeText,
                                  ),
                              ],
                            ),
                          ],
                        ],
                      ),
                    ),
                    if (!_isWeb) ...[
                      SizedBox(height: desktop ? 16 : 14),
                      AnimatedBuilder(
                        animation: _manager,
                        builder: (context, _) => CelstGroupedList(
                          children: [
                            CelstGroupedRow(
                              icon: Icons.verified_rounded,
                              iconBg: p.accent,
                              title: '当前版本',
                              trailing: Text(
                                _currentLabel,
                                style: IosText.footnote(color: p.secondaryLabel)
                                    .copyWith(fontFeatures: IosText.tabular),
                              ),
                            ),
                            CelstGroupedRow(
                              key: AboutScreen.updateChannelRowKey,
                              icon: Icons.track_changes_rounded,
                              iconBg: _isPreviewChannel ? p.orange : p.indigo,
                              title: '更新通道',
                              trailing: Text(
                                releaseChannelDisplayName(_updateChannel),
                                style:
                                    IosText.footnote(color: p.secondaryLabel),
                              ),
                              showChevron: true,
                              onTap: _checking ? null : _confirmSwitchChannel,
                            ),
                            CelstGroupedRow(
                              key: AboutScreen.checkUpdateRowKey,
                              icon: Icons.system_update_alt_rounded,
                              iconBg: p.green,
                              title: '检查新版本',
                              trailing: _updateRowTrailing(p),
                              showChevron: showChevron,
                              onTap: _checking ? null : _checkForUpdates,
                            ),
                            CelstGroupedRow(
                              icon: Icons.autorenew_rounded,
                              iconBg: p.teal,
                              title: '自动检测更新',
                              showChevron: false,
                              trailing: Switch.adaptive(
                                key: AboutScreen.autoUpdateSwitchKey,
                                value: _manager.autoUpdateEnabled,
                                onChanged: (val) =>
                                    _manager.setAutoUpdateEnabled(val),
                              ),
                              onTap: () => _manager.setAutoUpdateEnabled(
                                !_manager.autoUpdateEnabled,
                              ),
                            ),
                            if (_isAndroid)
                              CelstGroupedRow(
                                icon: Icons.security_rounded,
                                iconBg: p.indigo,
                                title: 'Shizuku 静默安装',
                                subtitle: _manager.shizukuStatusSubtitle(),
                                showChevron: false,
                                trailing: Switch.adaptive(
                                  key: AboutScreen.shizukuSwitchKey,
                                  value: _manager.shizukuEnabled,
                                  onChanged: _toggleShizuku,
                                ),
                                onTap: () =>
                                    _toggleShizuku(!_manager.shizukuEnabled),
                              ),
                          ],
                        ),
                      ),
                    ],
                    if (!_isWeb && _updateAvailable && _latest != null) ...[
                      SizedBox(height: desktop ? 16 : 14),
                      AnimatedBuilder(
                        animation: _manager,
                        builder: (context, _) {
                          final directReady =
                              _manager.canDirectDownloadActiveRelease;
                          final isBusy = _manager.isBusyDownloading;
                          final isReadyToInstall =
                              _manager.phase == AppUpdatePhase.readyToInstall;
                          return _UpdateAvailableCard(
                            info: _latest!,
                            currentLabel: _currentLabel,
                            primaryLabel: isBusy
                                ? '查看进度'
                                : (isReadyToInstall
                                    ? '立即安装'
                                    : (directReady ? '立即更新' : '前往下载')),
                            statusSubtitle: isBusy
                                ? (() {
                                    final ratio = _manager.progress;
                                    final pct = ratio != null
                                        ? '${(ratio * 100).round()}%'
                                        : '下载中';
                                    final spd = formatTransferSpeed(
                                      _manager.bytesPerSecond,
                                    );
                                    return spd.isNotEmpty
                                        ? '正在后台下载 $pct · $spd'
                                        : '正在后台下载 $pct';
                                  })()
                                : (isReadyToInstall ? '安装包已就绪，点击即可安装' : null),
                            onOpenDownload: () {
                              if (directReady || isBusy || isReadyToInstall) {
                                _showUpdateDialog(_latest!);
                              } else {
                                _openOrCopyUrl(
                                  _latest!.recommendedDownloadUrl,
                                );
                              }
                            },
                            onCopyLink: () =>
                                _copyUrl(_latest!.recommendedDownloadUrl),
                          );
                        },
                      ),
                    ],
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      children: [
                        CelstGroupedRow(
                          icon: Icons.language_rounded,
                          iconBg: p.indigo,
                          title: '官方网站',
                          showChevron: true,
                          onTap: () =>
                              _openOrCopyUrl(_officialSiteUrl, title: '官方网站'),
                        ),
                        CelstGroupedRow(
                          icon: Icons.new_releases_rounded,
                          iconBg: p.teal,
                          title: '更新日志',
                          showChevron: true,
                          onTap: () =>
                              _openOrCopyUrl(_changelogUrl, title: '更新日志'),
                        ),
                        CelstGroupedRow(
                          icon: Icons.gavel_rounded,
                          iconBg: p.secondaryLabel,
                          title: '开源许可',
                          showChevron: true,
                          onTap: () =>
                              _openOrCopyUrl(_licenseUrl, title: '开源许可'),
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
    );
  }
}

class _StatusPill extends StatelessWidget {
  final String label;
  final Color bg;
  final Color border;
  final Color fg;

  const _StatusPill({
    required this.label,
    required this.bg,
    required this.border,
    required this.fg,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        border: Border.all(color: border, width: 0.6),
      ),
      child: CelstOpticalText(
        label,
        textAlign: TextAlign.center,
        maxLines: 1,
        style: IosText.caption2(color: fg).copyWith(
          fontWeight: FontWeight.w600,
          fontFeatures: IosText.tabular,
        ),
      ),
    );
  }
}

class _UpdateAvailableCard extends StatelessWidget {
  final AppReleaseInfo info;
  final String currentLabel;
  final String primaryLabel;
  final String? statusSubtitle;
  final VoidCallback onOpenDownload;
  final VoidCallback onCopyLink;

  const _UpdateAvailableCard({
    required this.info,
    required this.currentLabel,
    this.primaryLabel = '前往下载',
    this.statusSubtitle,
    required this.onOpenDownload,
    required this.onCopyLink,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final latestLabel = formatAppVersionLabel(
      version: info.version,
    );
    final sameLabel = latestLabel == currentLabel;
    final date = info.formattedPublishedDate;

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.md,
        side: BorderSide(color: p.orangeBorder, width: 0.8),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                Icons.new_releases_rounded,
                size: 20,
                color: p.orange,
              ),
              const SizedBox(width: IosSpacing.s8),
              Text(
                '发现新版本',
                style: IosText.subheadline(color: p.label)
                    .copyWith(fontWeight: FontWeight.w600),
              ),
              const Spacer(),
              _StatusPill(
                label: latestLabel,
                bg: p.orangeBg,
                border: p.orangeBorder,
                fg: p.orangeText,
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s8),
          Text(
            sameLabel
                ? (date.isNotEmpty
                    ? '有新的可用更新 · 发布日期：$date'
                    : '有新的可用更新')
                : (date.isNotEmpty
                    ? '当前 $currentLabel · 发布日期：$date'
                    : '当前 $currentLabel'),
            style: IosText.caption1(color: p.secondaryLabel).copyWith(
              fontFeatures: IosText.tabular,
            ),
          ),
          const SizedBox(height: IosSpacing.s4),
          Text(
            statusSubtitle ?? '覆盖安装不会丢失本地记录与登录状态。',
            style: IosText.caption1(
              color: statusSubtitle != null ? p.accent : p.secondaryLabel,
            ).copyWith(
              fontFeatures: IosText.tabular,
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          Row(
            children: [
              Expanded(
                child: GlassButton(
                  variant: GlassButtonVariant.filled,
                  onPressed: onOpenDownload,
                  child: Text(primaryLabel),
                ),
              ),
              const SizedBox(width: IosSpacing.s8),
              Expanded(
                child: GlassButton(
                  variant: GlassButtonVariant.glass,
                  onPressed: onCopyLink,
                  child: const Text('复制下载链接'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
