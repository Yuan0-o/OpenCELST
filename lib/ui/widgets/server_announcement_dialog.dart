import 'package:flutter/material.dart';

import '../../core/announcement/announcement_service.dart';
import '../../core/fonts/glyph_guard.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// User action returned by [showServerAnnouncementDialog].
enum ServerAnnouncementAction {
  dismissOnce,
  hideToday,
}

/// Displays a modern iOS Liquid Glass modal for a server announcement.
///
/// Returns [ServerAnnouncementAction.hideToday] when the user taps "今日不再显示",
/// or [ServerAnnouncementAction.dismissOnce] when tapping "我知道了".
Future<ServerAnnouncementAction?> showServerAnnouncementDialog(
  BuildContext context,
  ServerAnnouncement announcement,
) async {
  await GlyphGuard.ensure('${announcement.title}\n${announcement.content}');
  if (!context.mounted) return null;
  return showDialog<ServerAnnouncementAction>(
    context: context,
    barrierDismissible: false,
    builder: (_) => ServerAnnouncementDialog(announcement: announcement),
  );
}

class ServerAnnouncementDialog extends StatelessWidget {
  static const Key dialogKey = ValueKey('server-announcement-dialog');
  static const Key titleKey = ValueKey('server-announcement-title');
  static const Key contentKey = ValueKey('server-announcement-content');
  static const Key hideTodayButtonKey =
      ValueKey('server-announcement-hide-today');
  static const Key confirmButtonKey = ValueKey('server-announcement-confirm');

  final ServerAnnouncement announcement;

  const ServerAnnouncementDialog({
    super.key,
    required this.announcement,
  });

  static String _formatLocalTimestamp(DateTime dt) {
    final local = dt.toLocal();
    final m = local.month.toString().padLeft(2, '0');
    final d = local.day.toString().padLeft(2, '0');
    final h = local.hour.toString().padLeft(2, '0');
    final min = local.minute.toString().padLeft(2, '0');
    return '${local.year}-$m-$d $h:$min';
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final hasTitle = announcement.title.isNotEmpty;
    final hasContent = announcement.content.isNotEmpty;

    return PopScope(
      canPop: false,
      child: CelstAlertDialog(
        key: dialogKey,
        material: GlassMaterial.modal,
        scrollable: true,
        centered: false,
        maxWidth: desktop ? 420.0 : 340.0,
        title: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            CelstPillBadge(
              label: '系统公告',
              color: p.accent,
              backgroundColor: p.accentSoft,
              borderColor: p.accentBorder,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              leading: Icon(
                Icons.campaign_rounded,
                size: 13,
                color: p.accent,
              ),
            ),
            if (hasTitle) ...[
              const SizedBox(height: IosSpacing.s12),
              Text(
                announcement.title,
                key: titleKey,
                textAlign: TextAlign.center,
                style: IosText.headline(color: p.label).copyWith(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (hasContent)
              DecoratedBox(
                decoration: ShapeDecoration(
                  color: p.tertiaryFill,
                  shape: CelstShape.squircle(IosRadius.md),
                ),
                child: Padding(
                  padding: const EdgeInsets.all(IosSpacing.s12),
                  child: Text(
                    announcement.content,
                    key: contentKey,
                    textAlign: TextAlign.start,
                    style: IosText.subheadline(color: p.textBody).copyWith(
                      height: 1.55,
                    ),
                  ),
                ),
              ),
            if (announcement.updatedAt != null) ...[
              const SizedBox(height: IosSpacing.s8),
              Text(
                '更新于 ${_formatLocalTimestamp(announcement.updatedAt!)}',
                textAlign: TextAlign.end,
                style: IosText.caption1(color: p.secondaryLabel).copyWith(
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ],
        ),
        actions: [
          CelstAlertAction(
            label: const Text('今日不再显示', key: hideTodayButtonKey),
            onPressed: () => Navigator.of(context).pop(
              ServerAnnouncementAction.hideToday,
            ),
          ),
          CelstAlertAction(
            label: const Text('我知道了', key: confirmButtonKey),
            isDefault: true,
            onPressed: () => Navigator.of(context).pop(
              ServerAnnouncementAction.dismissOnce,
            ),
          ),
        ],
      ),
    );
  }
}
