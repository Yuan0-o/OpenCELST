import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/app_version.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/update/update_channel_store.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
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

  final AuthController authController;
  final bool? isWebOverride;
  final String currentVersion;
  final int currentBuildNumber;
  final String currentBuildId;
  final String releaseChannel;
  final String? initialUpdateChannel;
  final Future<bool> Function(String url)? urlOpener;

  const AboutScreen({
    super.key,
    required this.authController,
    this.isWebOverride,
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
    final latestLabel = formatAppVersionLabel(version: info.version);
    final sameLabel = latestLabel == _currentLabel;
    final publishedDate = info.formattedPublishedDate;
    final downloadUrl = info.recommendedDownloadUrl;
    final action = await showDialog<String>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('发现新版本', style: IosText.headline(color: p.label)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              if (sameLabel) ...[
                Text(
                  '可用更新：$latestLabel',
                  textAlign: TextAlign.center,
                  style: IosText.subheadline(color: p.accent).copyWith(
                    fontWeight: FontWeight.w600,
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ] else ...[
                Text(
                  '当前版本：$_currentLabel',
                  textAlign: TextAlign.center,
                  style: IosText.footnote(color: p.secondaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
                const SizedBox(height: IosSpacing.s4),
                Text(
                  '最新版本：$latestLabel',
                  textAlign: TextAlign.center,
                  style: IosText.subheadline(color: p.accent).copyWith(
                    fontWeight: FontWeight.w600,
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ],
              if (publishedDate.isNotEmpty) ...[
                const SizedBox(height: IosSpacing.s4),
                Text(
                  '发布日期：$publishedDate',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ],
              const SizedBox(height: IosSpacing.s12),
              Text(
                '覆盖安装不会丢失本地记录与登录状态。',
                textAlign: TextAlign.center,
                style: IosText.caption1(color: p.secondaryLabel),
              ),
            ],
          ),
          actions: [
            CelstAlertAction(
              label: const Text('稍后'),
              onPressed: () => Navigator.of(ctx).pop(),
            ),
            CelstAlertAction(
              label: const Text('复制链接'),
              onPressed: () => Navigator.of(ctx).pop('copy'),
            ),
            CelstAlertAction(
              label: const Text('前往下载'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop('download'),
            ),
          ],
        );
      },
    );
    if (!mounted) return;
    if (action == 'download') {
      await _openOrCopyUrl(downloadUrl);
    } else if (action == 'copy') {
      await _copyUrl(downloadUrl);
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
                      CelstGroupedList(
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
                              style: IosText.footnote(color: p.secondaryLabel),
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
                        ],
                      ),
                    ],
                    if (!_isWeb && _updateAvailable && _latest != null) ...[
                      SizedBox(height: desktop ? 16 : 14),
                      _UpdateAvailableCard(
                        info: _latest!,
                        currentLabel: _currentLabel,
                        onOpenDownload: () =>
                            _openOrCopyUrl(_latest!.recommendedDownloadUrl),
                        onCopyLink: () =>
                            _copyUrl(_latest!.recommendedDownloadUrl),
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
  final VoidCallback onOpenDownload;
  final VoidCallback onCopyLink;

  const _UpdateAvailableCard({
    required this.info,
    required this.currentLabel,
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
            '覆盖安装不会丢失本地记录与登录状态。',
            style: IosText.caption1(color: p.secondaryLabel),
          ),
          const SizedBox(height: IosSpacing.s12),
          Row(
            children: [
              Expanded(
                child: GlassButton(
                  variant: GlassButtonVariant.filled,
                  onPressed: onOpenDownload,
                  child: const Text('前往下载'),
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
