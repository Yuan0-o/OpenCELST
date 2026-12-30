import 'package:flutter/material.dart';

import '../../core/app_version.dart';
import '../../core/update/app_update_manager.dart';
import '../../core/update/app_update_types.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Shows the iOS Liquid Glass update confirmation & real-time download dialog.
Future<void> showAppUpdateDialog(
  BuildContext context, {
  required AppUpdateManager manager,
  required Future<void> Function(String url) onOpenExternalUrl,
  required Future<void> Function(String url) onCopyUrl,
  bool Function()? canAutoInstallNow,
}) async {
  if (manager.isDialogOpen) return;
  manager.markDialogOpened();
  try {
    await showDialog<void>(
      context: context,
      barrierDismissible: true,
      builder: (_) => AppUpdateDialog(
        manager: manager,
        onOpenExternalUrl: onOpenExternalUrl,
        onCopyUrl: onCopyUrl,
        canAutoInstallNow: canAutoInstallNow,
      ),
    );
  } finally {
    manager.markDialogClosed();
  }
}

class AppUpdateDialog extends StatelessWidget {
  static const Key dialogKey = ValueKey('app-update-dialog');
  static const Key installNowButtonKey = ValueKey('app-update-install-now');
  static const Key backgroundButtonKey = ValueKey('app-update-background');
  static const Key cancelDownloadButtonKey = ValueKey('app-update-cancel');
  static const Key retryButtonKey = ValueKey('app-update-retry');
  static const Key progressBarKey = ValueKey('app-update-progress-bar');

  final AppUpdateManager manager;
  final Future<void> Function(String url) onOpenExternalUrl;
  final Future<void> Function(String url) onCopyUrl;
  final bool Function()? canAutoInstallNow;

  const AppUpdateDialog({
    super.key,
    required this.manager,
    required this.onOpenExternalUrl,
    required this.onCopyUrl,
    this.canAutoInstallNow,
  });

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: manager,
      builder: (context, _) {
        final p = CelstColors.of(context);
        final phase = manager.phase;
        final info = manager.availableRelease;
        final target = manager.activeTarget;
        final currentLabel =
            formatAppVersionLabel(version: manager.currentVersion);
        final latestLabel = info != null
            ? formatAppVersionLabel(version: info.version)
            : '';
        final downloadUrl = manager.preferredDownloadUrl;

        if (phase == AppUpdatePhase.downloading ||
            phase == AppUpdatePhase.verifying) {
          final ratio = manager.progress;
          final pctText =
              ratio != null ? '${(ratio * 100).clamp(0, 100).round()}%' : '下载中';
          final sizeText = manager.totalBytes > 0
              ? '${formatByteSize(manager.receivedBytes)} / ${formatByteSize(manager.totalBytes)}'
              : formatByteSize(manager.receivedBytes);
          final speedText = formatTransferSpeed(manager.bytesPerSecond);

          return CelstAlertDialog(
            key: dialogKey,
            title: Text(
              phase == AppUpdatePhase.verifying ? '正在校验安装包' : '正在下载更新',
              style: IosText.headline(color: p.label),
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (latestLabel.isNotEmpty)
                  Text(
                    latestLabel,
                    textAlign: TextAlign.center,
                    style: IosText.footnote(color: p.accent).copyWith(
                      fontWeight: FontWeight.w600,
                      fontFeatures: IosText.tabular,
                    ),
                  ),
                const SizedBox(height: IosSpacing.s16),
                ClipRRect(
                  borderRadius: BorderRadius.circular(IosRadius.capsule),
                  child: SizedBox(
                    key: progressBarKey,
                    height: 8,
                    child: DecoratedBox(
                      decoration: BoxDecoration(color: p.tertiaryFill),
                      child: ratio != null
                          ? FractionallySizedBox(
                              alignment: Alignment.centerLeft,
                              widthFactor: ratio.clamp(0.0, 1.0),
                              child: DecoratedBox(
                                decoration: BoxDecoration(
                                  borderRadius:
                                      BorderRadius.circular(IosRadius.capsule),
                                  gradient: LinearGradient(
                                    colors: [
                                      Color.lerp(p.accent, Colors.white, 0.14) ??
                                          p.accent,
                                      p.accent,
                                    ],
                                  ),
                                ),
                              ),
                            )
                          : LinearProgressIndicator(
                              backgroundColor: Colors.transparent,
                              valueColor:
                                  AlwaysStoppedAnimation<Color>(p.accent),
                            ),
                    ),
                  ),
                ),
                const SizedBox(height: IosSpacing.s12),
                Row(
                  children: [
                    Text(
                      pctText,
                      style: IosText.subheadline(color: p.label).copyWith(
                        fontWeight: FontWeight.w700,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                    const SizedBox(width: IosSpacing.s8),
                    Expanded(
                      child: Text(
                        speedText.isNotEmpty ? '$sizeText · $speedText' : sizeText,
                        textAlign: TextAlign.end,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.caption1(color: p.secondaryLabel).copyWith(
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: IosSpacing.s8),
                Text(
                  '可点击「后台继续」，下载完成后将自动提示安装。',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel),
                ),
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消下载', key: cancelDownloadButtonKey),
                isDestructive: true,
                onPressed: () {
                  manager.cancelDownload();
                  Navigator.of(context).pop();
                },
              ),
              CelstAlertAction(
                label: const Text('后台继续', key: backgroundButtonKey),
                isDefault: true,
                onPressed: () {
                  manager.continueInBackground();
                  Navigator.of(context).pop();
                  CelstToast.show(context, '已转入后台下载，可在底部进度条查看');
                },
              ),
            ],
          );
        }

        if (phase == AppUpdatePhase.installing) {
          return CelstAlertDialog(
            key: dialogKey,
            title: Text('正在安装更新', style: IosText.headline(color: p.label)),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const SizedBox(height: IosSpacing.s8),
                SizedBox(
                  width: 28,
                  height: 28,
                  child: CircularProgressIndicator(
                    strokeWidth: 2.6,
                    color: p.accent,
                  ),
                ),
                const SizedBox(height: IosSpacing.s16),
                Text(
                  manager.statusMessage.isNotEmpty
                      ? manager.statusMessage
                      : '正在启动安装程序…',
                  textAlign: TextAlign.center,
                  style: IosText.footnote(color: p.secondaryLabel),
                ),
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('关闭'),
                onPressed: () => Navigator.of(context).pop(),
              ),
            ],
          );
        }

        if (phase == AppUpdatePhase.readyToInstall) {
          return CelstAlertDialog(
            key: dialogKey,
            title: Text('安装包已就绪', style: IosText.headline(color: p.label)),
            content: Text(
              manager.statusMessage.isNotEmpty
                  ? manager.statusMessage
                  : '新版本安装包已下载完成，点击「立即安装」即可覆盖升级，不会丢失本地记录与登录状态。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.secondaryLabel),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('稍后'),
                onPressed: () {
                  manager.continueInBackground();
                  Navigator.of(context).pop();
                },
              ),
              CelstAlertAction(
                label: const Text('立即安装', key: installNowButtonKey),
                isDefault: true,
                onPressed: () {
                  manager.installDownloadedPackage();
                },
              ),
            ],
          );
        }

        if (phase == AppUpdatePhase.installed) {
          return CelstAlertDialog(
            key: dialogKey,
            title: Text('安装已启动', style: IosText.headline(color: p.label)),
            content: Text(
              manager.statusMessage.isNotEmpty
                  ? manager.statusMessage
                  : '请按系统提示完成覆盖安装。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.secondaryLabel),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('完成'),
                isDefault: true,
                onPressed: () => Navigator.of(context).pop(),
              ),
            ],
          );
        }

        if (phase == AppUpdatePhase.error) {
          return CelstAlertDialog(
            key: dialogKey,
            title: Text('更新失败', style: IosText.headline(color: p.label)),
            content: Text(
              manager.errorMessage?.isNotEmpty == true
                  ? manager.errorMessage!
                  : '下载或安装失败，请稍后重试。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.secondaryLabel),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('关闭'),
                onPressed: () {
                  manager.dismissError();
                  Navigator.of(context).pop();
                },
              ),
              if (manager.downloadedFilePath != null &&
                  manager.downloadedFilePath!.isNotEmpty)
                CelstAlertAction(
                  label: const Text('重试安装', key: retryButtonKey),
                  isDefault: true,
                  onPressed: () => manager.installDownloadedPackage(),
                )
              else if (manager.canDirectDownloadActiveRelease)
                CelstAlertAction(
                  label: const Text('重试下载', key: retryButtonKey),
                  isDefault: true,
                  onPressed: () => manager.startDownload(
                    canAutoInstallNow: canAutoInstallNow,
                  ),
                ),
            ],
          );
        }

        // Default confirmation state (`available` / `idle`)
        final sameLabel = latestLabel.isNotEmpty && latestLabel == currentLabel;
        final publishedDate = info?.formattedPublishedDate ?? '';
        final canDirect = manager.canDirectDownloadActiveRelease;
        final sizeBytes = target?.expectedBytes;

        return CelstAlertDialog(
          key: dialogKey,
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
                  '当前版本：$currentLabel',
                  textAlign: TextAlign.center,
                  style: IosText.footnote(color: p.secondaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
                if (latestLabel.isNotEmpty) ...[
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
              if (canDirect && sizeBytes != null && sizeBytes > 0) ...[
                const SizedBox(height: IosSpacing.s4),
                Text(
                  '安装包大小：${formatByteSize(sizeBytes)}',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
              ],
              if (canDirect &&
                  manager.isAndroid &&
                  manager.shizukuEnabled &&
                  manager.shizukuStatus == ShizukuStatus.ready) ...[
                const SizedBox(height: IosSpacing.s8),
                CelstPillBadge(
                  label: 'Shizuku 静默安装已就绪',
                  color: p.greenText,
                  backgroundColor: p.greenBg,
                  borderColor: p.greenBorder,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                ),
              ],
              const SizedBox(height: IosSpacing.s12),
              Text(
                canDirect
                    ? '将直接在应用内下载安装包并支持后台继续；覆盖安装不会丢失本地记录与登录状态。'
                    : '覆盖安装不会丢失本地记录与登录状态。',
                textAlign: TextAlign.center,
                style: IosText.caption1(color: p.secondaryLabel),
              ),
            ],
          ),
          actions: canDirect
              ? [
                  CelstAlertAction(
                    label: const Text('稍后'),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                  CelstAlertAction(
                    label: const Text('立即更新', key: installNowButtonKey),
                    isDefault: true,
                    onPressed: () {
                      manager.startDownload(
                        canAutoInstallNow: canAutoInstallNow,
                      );
                    },
                  ),
                ]
              : [
                  CelstAlertAction(
                    label: const Text('稍后'),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                  CelstAlertAction(
                    label: const Text('复制链接'),
                    onPressed: () {
                      Navigator.of(context).pop();
                      onCopyUrl(downloadUrl);
                    },
                  ),
                  CelstAlertAction(
                    label: const Text('前往下载'),
                    isDefault: true,
                    onPressed: () {
                      Navigator.of(context).pop();
                      onOpenExternalUrl(downloadUrl);
                    },
                  ),
                ],
        );
      },
    );
  }
}

/// Compact floating Liquid Glass pill shown while an update downloads in the
/// background or waits for installation confirmation.
class AppUpdateFloatingBanner extends StatelessWidget {
  static const Key bannerKey = ValueKey('app-update-floating-banner');

  final AppUpdateManager manager;
  final VoidCallback onTap;

  const AppUpdateFloatingBanner({
    super.key,
    required this.manager,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: manager,
      builder: (context, _) {
        if (!manager.showBackgroundBanner) {
          return const SizedBox.shrink();
        }
        final p = CelstColors.of(context);
        final phase = manager.phase;
        final ratio = manager.progress;
        final speed = formatTransferSpeed(manager.bytesPerSecond);

        final IconData icon;
        final Color accentColor;
        final String label;

        switch (phase) {
          case AppUpdatePhase.readyToInstall:
            icon = Icons.system_update_alt_rounded;
            accentColor = p.green;
            label = '更新包已就绪 · 点击安装';
            break;
          case AppUpdatePhase.error:
            icon = Icons.error_outline_rounded;
            accentColor = p.red;
            label = '更新下载失败 · 点击重试';
            break;
          case AppUpdatePhase.verifying:
            icon = Icons.verified_user_rounded;
            accentColor = p.accent;
            label = '正在校验安装包…';
            break;
          default:
            icon = Icons.downloading_rounded;
            accentColor = p.accent;
            final pct =
                ratio != null ? '${(ratio * 100).clamp(0, 100).round()}%' : '下载中';
            label = speed.isNotEmpty
                ? '正在下载更新 $pct · $speed'
                : '正在下载更新 $pct';
            break;
        }

        return Align(
          alignment: Alignment.bottomCenter,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s16),
            child: PressableScale(
              child: GestureDetector(
                key: bannerKey,
                behavior: HitTestBehavior.opaque,
                onTap: onTap,
                child: GlassSurface(
                  material: GlassMaterial.chrome,
                  shape: CelstShape.squircle(
                    IosRadius.capsule,
                    side: BorderSide(color: p.borderSubtle, width: 0.7),
                  ),
                  elevated: true,
                  sheen: true,
                  padding: const EdgeInsets.symmetric(
                    horizontal: IosSpacing.s16,
                    vertical: IosSpacing.s8,
                  ),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minHeight: 36,
                      maxWidth: 420,
                    ),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(icon, size: 18, color: accentColor),
                            const SizedBox(width: IosSpacing.s8),
                            Flexible(
                              child: Text(
                                label,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style:
                                    IosText.footnote(color: p.label).copyWith(
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: IosText.tabular,
                                ),
                              ),
                            ),
                            const SizedBox(width: IosSpacing.s8),
                            Icon(
                              Icons.chevron_right_rounded,
                              size: 18,
                              color: p.secondaryLabel,
                            ),
                          ],
                        ),
                        if (manager.isBusyDownloading && ratio != null) ...[
                          const SizedBox(height: 6),
                          ClipRRect(
                            borderRadius:
                                BorderRadius.circular(IosRadius.capsule),
                            child: SizedBox(
                              height: 3,
                              child: DecoratedBox(
                                decoration:
                                    BoxDecoration(color: p.tertiaryFill),
                                child: FractionallySizedBox(
                                  alignment: Alignment.centerLeft,
                                  widthFactor: ratio.clamp(0.0, 1.0),
                                  child: ColoredBox(color: accentColor),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}
