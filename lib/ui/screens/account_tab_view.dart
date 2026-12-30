import 'dart:async';
import 'dart:ui' as ui;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/app_version.dart';
import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/history/exam_history_store.dart';
import '../../core/update/app_update_manager.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import '../widgets/auth_verification_widgets.dart';
import '../widgets/tab_hero_card.dart';
import '../widgets/verification_code_button.dart';
import 'about_screen.dart';
import 'issue_screen.dart';
import 'pro_membership_page.dart';
import 'settings_pages.dart';

/// Circular iOS Liquid Glass light/dark theme toggle button used exclusively
/// in the top-right corner of the Account tab.
class AccountThemeToggleButton extends StatelessWidget {
  final Key? buttonKey;

  const AccountThemeToggleButton({super.key, this.buttonKey});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final controller = ThemeControllerScope.maybeOf(context);
    final isDark = p.isDark;
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final icon = isDark ? Icons.light_mode_rounded : Icons.dark_mode_rounded;
    final iconColor = isDark ? p.orange : p.indigo;

    return Tooltip(
      message: isDark ? '切换到浅色模式' : '切换到深色模式',
      child: PressableScale(
        child: GlassSurface(
          material: GlassMaterial.thin,
          shape: CircleBorder(
            side: BorderSide(
              color: p.isDark
                  ? Colors.white.withValues(alpha: 0.16)
                  : Colors.white.withValues(alpha: 0.80),
              width: 0.75,
            ),
          ),
          elevated: true,
          sheen: false,
          child: SizedBox(
            width: IosSpacing.s44,
            height: IosSpacing.s44,
            child: IconButton(
              key: buttonKey,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints.tightFor(
                width: IosSpacing.s44,
                height: IosSpacing.s44,
              ),
              hoverColor: p.tertiaryFill,
              focusColor: Colors.transparent,
              highlightColor: Colors.transparent,
              splashColor: Colors.transparent,
              onPressed: controller == null
                  ? null
                  : () {
                      controller.setMode(
                        isDark ? ThemeMode.light : ThemeMode.dark,
                      );
                    },
              icon: AnimatedSwitcher(
                duration: disableAnim
                    ? Duration.zero
                    : const Duration(milliseconds: 220),
                transitionBuilder: (child, anim) => RotationTransition(
                  turns: Tween<double>(begin: 0.85, end: 1.0).animate(anim),
                  child: FadeTransition(opacity: anim, child: child),
                ),
                child: Icon(
                  icon,
                  key: ValueKey<bool>(isDark),
                  size: 20,
                  color: iconColor,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

String _formatAccountDate(int ts) {
  final dt = DateTime.fromMillisecondsSinceEpoch(ts * 1000).toLocal();
  return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
}

class AccountTabView extends StatelessWidget {
  static const Key themeToggleKey = ValueKey('account-theme-toggle');

  final AuthController authController;
  final ScrollController? scrollController;
  final bool? isWebOverride;
  final ExamHistoryStore? historyStore;
  final AppUpdateManager? updateManager;
  final ThemeController? themeController;
  final VoidCallback? onGoHome;

  const AccountTabView({
    super.key,
    required this.authController,
    this.scrollController,
    this.isWebOverride,
    this.historyStore,
    this.updateManager,
    this.themeController,
    this.onGoHome,
  });

  bool get _isWeb => isWebOverride ?? kIsWeb;

  ImageProvider? _resolveAvatarImage(UserAccount? user) {
    final memBytes = authController.avatarBytes;
    if (memBytes != null && memBytes.isNotEmpty) {
      return MemoryImage(memBytes);
    }
    final resolvedUrl = authController.resolveAvatarUrl(user?.avatarUrl);
    if (resolvedUrl != null && resolvedUrl.isNotEmpty) {
      return NetworkImage(resolvedUrl);
    }
    return null;
  }

  Future<void> _confirmLogout(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('退出登录？', style: IosText.headline(color: p.label)),
          content: Text(
            '退出后需重新登录才能访问账号、历史成绩与问题反馈。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('退出登录'),
              isDestructive: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (ok == true) {
      await authController.logout();
    }
  }

  Future<void> _openDeleteAccountFlow(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    final acknowledged = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _DeleteAccountWarningDialog(
        user: user,
        formatDate: _formatAccountDate,
      ),
    );
    if (acknowledged != true || !context.mounted) return;
    await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _DeleteAccountVerifyDialog(
        authController: authController,
        user: user,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);

    return AnimatedBuilder(
      animation: authController,
      builder: (context, _) {
        final user = authController.user;
        final avatarImage = _resolveAvatarImage(user);
        return ScrollConfiguration(
          behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
          child: SingleChildScrollView(
            controller: scrollController,
            physics: const BouncingScrollPhysics(),
            padding: celstTabScrollPadding(context),
            child: Align(
              alignment: Alignment.topCenter,
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    CelstTabHeroCard(
                      leading: CelstTabHeroBadge.avatar(
                        key: ValueKey(
                          'hero-avatar-${user?.userId ?? ''}-${user?.avatarUrl ?? ''}-${authController.avatarRevision}',
                        ),
                        image: avatarImage,
                        initial: user?.avatarInitial,
                        seedKey: user?.userId,
                      ),
                      title: user?.username ?? '账号',
                      badge: user == null
                          ? null
                          : (user.isProActive ? 'Premium' : '免费版'),
                      subtitle: user != null ? 'ID: ${user.userId}' : '未登录',
                      trailing: const AccountThemeToggleButton(
                        buttonKey: themeToggleKey,
                      ),
                    ),
                    if (user != null) ...[
                      SizedBox(height: desktop ? 16 : 14),
                      CelstGroupedList(
                        children: [
                          CelstGroupedRow(
                            icon: Icons.workspace_premium_rounded,
                            iconBg: user.isProActive ? p.orange : p.accent,
                            title: 'OpenCELST Premium',
                            trailing: Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 9,
                                vertical: 3,
                              ),
                              decoration: BoxDecoration(
                                color:
                                    user.isProActive ? p.greenBg : p.orangeBg,
                                borderRadius: BorderRadius.circular(
                                  IosRadius.capsule,
                                ),
                                border: Border.all(
                                  color: user.isProActive
                                      ? p.greenBorder
                                      : p.orangeBorder,
                                  width: 0.6,
                                ),
                              ),
                              child: Transform.translate(
                                offset: const Offset(0, -0.6),
                                child: Text(
                                  user.isProActive ? '已开通' : '去开通',
                                  textHeightBehavior: const TextHeightBehavior(
                                    applyHeightToFirstAscent: false,
                                    applyHeightToLastDescent: false,
                                    leadingDistribution:
                                        TextLeadingDistribution.even,
                                  ),
                                  strutStyle: const StrutStyle(
                                    fontSize: 11,
                                    height: 1.0,
                                    forceStrutHeight: true,
                                  ),
                                  style: IosText.caption2(
                                    color: user.isProActive
                                        ? p.greenText
                                        : p.orangeText,
                                  ).copyWith(
                                    fontWeight: FontWeight.w600,
                                    height: 1.0,
                                    fontFeatures: IosText.tabular,
                                  ),
                                ),
                              ),
                            ),
                            showChevron: true,
                            onTap: () {
                              final route = ModalRoute.of(context);
                              if (route != null && !route.isCurrent) return;
                              openProMembershipPage(
                                context,
                                authController,
                                onStartPractice: onGoHome,
                              );
                            },
                          ),
                          if (user.hasEmail)
                            CelstGroupedRow(
                              icon: Icons.confirmation_number_rounded,
                              iconBg: p.pink,
                              title: '邀请码',
                              showChevron: true,
                              onTap: () {
                                final route = ModalRoute.of(context);
                                if (route != null && !route.isCurrent) return;
                                Navigator.of(context).push(
                                  CelstPageRoute<void>(
                                    builder: (_) => InviteCodesPage(
                                      authController: authController,
                                    ),
                                  ),
                                );
                              },
                            ),
                        ],
                      ),
                    ],
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      children: [
                        CelstGroupedRow(
                          icon: Icons.shield_rounded,
                          iconBg: p.indigo,
                          title: '账号与安全',
                          showChevron: true,
                          onTap: () {
                            final route = ModalRoute.of(context);
                            if (route != null && !route.isCurrent) return;
                            Navigator.of(context).push(
                              CelstPageRoute<void>(
                                builder: (_) => AccountSecurityPage(
                                  authController: authController,
                                ),
                              ),
                            );
                          },
                        ),
                        CelstGroupedRow(
                          icon: Icons.settings_rounded,
                          iconBg: p.secondaryLabel,
                          title: '设置',
                          showChevron: true,
                          onTap: () {
                            final route = ModalRoute.of(context);
                            if (route != null && !route.isCurrent) return;
                            Navigator.of(context).push(
                              CelstPageRoute<void>(
                                builder: (_) => SettingsPage(
                                  authController: authController,
                                  historyStore: historyStore,
                                  updateManager: updateManager,
                                  themeController: themeController,
                                  isWeb: _isWeb,
                                ),
                              ),
                            );
                          },
                        ),
                      ],
                    ),
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      children: [
                        CelstGroupedRow(
                          icon: Icons.support_agent_rounded,
                          iconBg: p.green,
                          title: '反馈与支持',
                          showChevron: true,
                          onTap: () {
                            final route = ModalRoute.of(context);
                            if (route != null && !route.isCurrent) return;
                            Navigator.of(context).push(
                              CelstPageRoute<void>(
                                builder: (_) => IssueScreen(
                                  authController: authController,
                                ),
                              ),
                            );
                          },
                        ),
                        if (!_isWeb)
                          CelstGroupedRow(
                            icon: Icons.info_rounded,
                            iconBg: p.teal,
                            title: '关于 OpenCELST',
                            trailing: Text(
                              'v$kAppVersion',
                              style: IosText.caption1(color: p.secondaryLabel)
                                  .copyWith(fontFeatures: IosText.tabular),
                            ),
                            showChevron: true,
                            onTap: () {
                              final route = ModalRoute.of(context);
                              if (route != null && !route.isCurrent) return;
                              Navigator.of(context).push(
                                CelstPageRoute<void>(
                                  builder: (_) => AboutScreen(
                                    authController: authController,
                                    updateManager: updateManager,
                                    isWebOverride: isWebOverride,
                                  ),
                                ),
                              );
                            },
                          ),
                      ],
                    ),
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      children: [
                        CelstGroupedRow(
                          icon: Icons.logout_rounded,
                          iconBg: p.orange,
                          title: '退出登录',
                          showChevron: true,
                          onTap: () => _confirmLogout(context),
                        ),
                        if (user != null)
                          CelstGroupedRow(
                            icon: Icons.person_off_rounded,
                            iconBg: p.red,
                            title: '注销账号',
                            showChevron: true,
                            onTap: () => _openDeleteAccountFlow(context),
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
  }
}

String _formatEmailCooldownDate(int epochSec) {
  final dt = DateTime.fromMillisecondsSinceEpoch(epochSec * 1000, isUtc: true)
      .add(const Duration(hours: 8));
  String two(int v) => v.toString().padLeft(2, '0');
  return '${dt.year}-${two(dt.month)}-${two(dt.day)} ${two(dt.hour)}:${two(dt.minute)}';
}

String _formatEmailCooldownRemaining(int targetEpochSec) {
  final nowSec = DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final diff = targetEpochSec > nowSec ? targetEpochSec - nowSec : 0;
  final days = diff ~/ 86400;
  final hours = (diff % 86400 + 3599) ~/ 3600;
  if (days >= 1) return '$days 天';
  if (hours >= 1) return '$hours 小时';
  return '不到 1 小时';
}

/// Secondary settings page for nickname, email binding, and password management.
class AccountSecurityPage extends StatelessWidget {
  final AuthController authController;

  const AccountSecurityPage({
    super.key,
    required this.authController,
  });

  Future<void> _openChangeNicknameDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    final updated = await showDialog<bool>(
      context: context,
      builder: (_) => _ChangeNicknameDialog(
        authController: authController,
        currentUsername: user.username,
      ),
    );
    if (updated == true && context.mounted) {
      CelstToast.show(context, '昵称已更新');
    }
  }

  Future<void> _openBindEmailDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    if (user.isEmailInCooldown) {
      try {
        await authController.refreshMe();
      } catch (_) {}
      if (!context.mounted) return;
      final latest = authController.user;
      if (latest == null) return;
      if (latest.isEmailInCooldown && latest.emailRebindAvailableAt != null) {
        final avail = latest.emailRebindAvailableAt!;
        final rem = _formatEmailCooldownRemaining(avail);
        final dateLabel = _formatEmailCooldownDate(avail);
        await showDialog<void>(
          context: context,
          builder: (ctx) {
            final p = CelstColors.of(ctx);
            return CelstAlertDialog(
              title: Text(
                latest.hasEmail ? '暂不可换绑邮箱' : '暂不可重新绑定邮箱',
                style: IosText.headline(color: p.label),
              ),
              content: Text(
                latest.hasEmail
                    ? '当前处于 15 天邮箱冷却期内，暂不可换绑邮箱，还需等待 $rem（$dateLabel 后可操作）。如需解绑可先解绑当前邮箱，但解绑后在冷却期结束前将无法重新绑定。'
                    : '当前处于 15 天邮箱冷却期内，解绑后暂不可重新绑定邮箱，还需等待 $rem（$dateLabel 后可操作）。',
                style: IosText.footnote(color: p.secondaryLabel)
                    .copyWith(height: 1.5),
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('我知道了'),
                  isDefault: true,
                  onPressed: () => Navigator.of(ctx).pop(),
                ),
              ],
            );
          },
        );
        return;
      }
    }
    final activeUser = authController.user ?? user;
    final emailCtrl = TextEditingController();
    final codeCtrl = TextEditingController();
    String? err;
    String? info;
    bool submitting = false;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            title: Text(
              activeUser.hasEmail ? '换绑邮箱' : '绑定邮箱',
              style: IosText.headline(color: p.label),
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: emailCtrl,
                  keyboardType: TextInputType.emailAddress,
                  style: IosText.subheadline(color: p.label),
                  decoration: celstGlassInputDecoration(
                    p,
                    labelText: '邮箱地址',
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: codeCtrl,
                        keyboardType: TextInputType.number,
                        maxLength: 6,
                        style: IosText.subheadline(color: p.label),
                        decoration: celstGlassInputDecoration(
                          p,
                          labelText: '6 位验证码',
                          counterText: '',
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    VerificationCodeButton(
                      authController: authController,
                      purpose:
                          activeUser.hasEmail ? 'change_email' : 'bind_account',
                      emailProvider: () => emailCtrl.text,
                      onBeforeSend: () => setLocal(() {
                        err = null;
                        info = null;
                      }),
                      onSent: (cooldown) => setLocal(() {
                        err = null;
                        info = '验证码已发送，请查收邮件（${cooldown}s 后可重发）';
                      }),
                      onError: (msg) => setLocal(() {
                        info = null;
                        err = msg;
                      }),
                    ),
                  ],
                ),
                if (info != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    info!,
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.greenText),
                  ),
                ],
                if (err != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    err!,
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.red),
                  ),
                ],
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消'),
                onPressed: () => Navigator.of(ctx).pop(),
              ),
              CelstAlertAction(
                label: Text(submitting ? '提交中' : '确认绑定'),
                isDefault: true,
                onPressed: submitting
                    ? null
                    : () async {
                        setLocal(() {
                          submitting = true;
                          err = null;
                          info = null;
                        });
                        try {
                          final hadEmail =
                              authController.user?.hasEmail ?? false;
                          await authController.bindEmail(
                            email: emailCtrl.text.trim(),
                            code: codeCtrl.text.trim(),
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (context.mounted) {
                            CelstToast.show(context, hadEmail ? '邮箱换绑成功，已发送变更提示邮件' : '邮箱绑定成功',);
                          }
                        } on AuthApiException catch (e) {
                          setLocal(() {
                            submitting = false;
                            err = e.message;
                          });
                        }
                      },
              ),
            ],
          );
        },
      ),
    );
    emailCtrl.dispose();
    codeCtrl.dispose();
  }

  Future<void> _openUnbindEmailDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null || !user.hasEmail) return;
    if (user.isEmailInCooldown) {
      try {
        await authController.refreshMe();
      } catch (_) {}
      if (!context.mounted) return;
      final latest = authController.user;
      if (latest == null || !latest.hasEmail) return;
      if (latest.isEmailInCooldown && latest.emailRebindAvailableAt != null) {
        final avail = latest.emailRebindAvailableAt!;
        final rem = _formatEmailCooldownRemaining(avail);
        final dateLabel = _formatEmailCooldownDate(avail);
        final confirmed = await showDialog<bool>(
          context: context,
          barrierDismissible: false,
          builder: (ctx) {
            final p = CelstColors.of(ctx);
            return CelstAlertDialog(
              title: Text(
                '冷却期内解绑提醒',
                style: IosText.headline(color: p.label),
              ),
              content: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(
                    padding: const EdgeInsets.all(IosSpacing.s12),
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      color: p.redBg,
                      side: BorderSide(color: p.redBorder, width: 0.8),
                    ),
                    child: Text(
                      '当前账号正处于 15 天邮箱冷却期内（还需等待 $rem，预计 $dateLabel 后恢复）。\n\n你可以立刻解绑当前邮箱，但解绑后在冷却期结束前将无法重新绑定任何邮箱（包括原邮箱），期间无法通过邮箱登录或找回密码。确定要继续解绑吗？',
                      style: IosText.caption1(color: p.redText)
                          .copyWith(height: 1.5),
                    ),
                  ),
                ],
              ),
              actions: [
                CelstAlertAction(
                  label: const Text('取消'),
                  isDefault: true,
                  onPressed: () => Navigator.of(ctx).pop(false),
                ),
                CelstAlertAction(
                  label: const Text('仍要解绑'),
                  isDestructive: true,
                  onPressed: () => Navigator.of(ctx).pop(true),
                ),
              ],
            );
          },
        );
        if (confirmed != true || !context.mounted) return;
      }
    }
    final activeUser = authController.user ?? user;
    if (!activeUser.hasEmail) return;
    final unbound = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _UnbindEmailDialog(
        authController: authController,
        user: activeUser,
      ),
    );
    if (unbound == true && context.mounted) {
      CelstToast.show(context, '邮箱已解绑，已发送解绑安全通知');
    }
  }

  Future<void> _openChangePasswordDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    final oldCtrl = TextEditingController();
    final newCtrl = TextEditingController();
    final confirmCtrl = TextEditingController();
    String? err;
    bool submitting = false;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            title: Text('修改密码', style: IosText.headline(color: p.label)),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: oldCtrl,
                  obscureText: true,
                  decoration: celstGlassInputDecoration(p, labelText: '原密码'),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: newCtrl,
                  obscureText: true,
                  decoration: celstGlassInputDecoration(
                    p,
                    labelText: '新密码（6–72 位）',
                  ),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: confirmCtrl,
                  obscureText: true,
                  decoration: celstGlassInputDecoration(
                    p,
                    labelText: '确认新密码',
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  '修改后，其他设备（含网页端）的旧登录态将自动退出',
                  textAlign: TextAlign.center,
                  style: IosText.caption2(color: p.secondaryLabel),
                ),
                if (err != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    err!,
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.red),
                  ),
                ],
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消'),
                onPressed: () => Navigator.of(ctx).pop(),
              ),
              CelstAlertAction(
                label: Text(submitting ? '保存中' : '确认修改'),
                isDefault: true,
                onPressed: submitting
                    ? null
                    : () async {
                        if (newCtrl.text != confirmCtrl.text) {
                          setLocal(() => err = '两次输入的新密码不一致');
                          return;
                        }
                        if (oldCtrl.text == newCtrl.text) {
                          setLocal(() => err = '新密码不能与原密码相同');
                          return;
                        }
                        setLocal(() {
                          submitting = true;
                          err = null;
                        });
                        try {
                          await authController.changePassword(
                            currentPassword: oldCtrl.text,
                            newPassword: newCtrl.text,
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (context.mounted) {
                            CelstToast.show(context, '密码已修改，其他设备（含网页端）的旧登录态已退出');
                          }
                        } on AuthApiException catch (e) {
                          if (e.requireHumanVerify && ctx.mounted) {
                            final token = await showHumanVerifyDialog(
                              ctx,
                              authController: authController,
                              purpose: 'change_password',
                              riskSummary: e.riskSummary,
                              initialChallenge: e.humanChallenge,
                            );
                            if (token != null && token.isNotEmpty) {
                              try {
                                await authController.changePassword(
                                  currentPassword: oldCtrl.text,
                                  newPassword: newCtrl.text,
                                  humanToken: token,
                                );
                                if (ctx.mounted) Navigator.of(ctx).pop();
                                if (context.mounted) {
                                  CelstToast.show(context, '密码已修改，其他设备（含网页端）的旧登录态已退出');
                                }
                                return;
                              } on AuthApiException catch (e2) {
                                setLocal(() {
                                  submitting = false;
                                  err = e2.message;
                                });
                                return;
                              }
                            }
                          }
                          setLocal(() {
                            submitting = false;
                            err = e.message;
                          });
                        }
                      },
              ),
            ],
          );
        },
      ),
    );
    oldCtrl.dispose();
    newCtrl.dispose();
    confirmCtrl.dispose();
  }

  Future<void> _openResetPasswordByEmailDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null || !user.hasEmail) return;
    final emailCtrl = TextEditingController(text: user.email ?? '');
    final codeCtrl = TextEditingController();
    final newPwCtrl = TextEditingController();
    final captchaCtrl = TextEditingController();
    final captchaController = GraphicCaptchaController();
    String? captchaToken;
    String? err;
    bool submitting = false;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            title: Text('找回密码', style: IosText.headline(color: p.label)),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    '重置后，所有设备（含网页端）的旧登录态将自动退出，需使用新密码重新登录',
                    textAlign: TextAlign.center,
                    style: IosText.caption2(color: p.secondaryLabel),
                  ),
                  const SizedBox(height: 8),
                  TextField(
                    controller: emailCtrl,
                    readOnly: true,
                    decoration: celstGlassInputDecoration(p, labelText: '已绑定邮箱'),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: TextField(
                          controller: codeCtrl,
                          keyboardType: TextInputType.number,
                          maxLength: 6,
                          decoration: celstGlassInputDecoration(p, labelText: '6 位验证码')
                              .copyWith(counterText: ''),
                        ),
                      ),
                      const SizedBox(width: 8),
                      VerificationCodeButton(
                        authController: authController,
                        purpose: 'reset_password',
                        emailProvider: () => emailCtrl.text,
                        onSent: (cd) => CelstToast.show(context, '验证码已发送（${cd}s 后可重发）'),
                        onError: (m) => setLocal(() => err = m),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                  TextField(
                    controller: newPwCtrl,
                    obscureText: true,
                    decoration: celstGlassInputDecoration(p, labelText: '新密码（6–72 位）'),
                  ),
                  const SizedBox(height: 8),
                  GraphicCaptchaField(
                    authController: authController,
                    textController: captchaCtrl,
                    captchaController: captchaController,
                    onTokenChanged: (t) => captchaToken = t,
                  ),
                  if (err != null) ...[
                    const SizedBox(height: 8),
                    Text(
                      err!,
                      textAlign: TextAlign.center,
                      style: IosText.caption1(color: p.red),
                    ),
                  ],
                ],
              ),
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消'),
                onPressed: () => Navigator.of(ctx).pop(),
              ),
              CelstAlertAction(
                label: Text(submitting ? '重置中' : '确认重置'),
                isDefault: true,
                onPressed: submitting
                    ? null
                    : () async {
                        setLocal(() {
                          submitting = true;
                          err = null;
                        });
                        try {
                          await authController.resetPassword(
                            email: emailCtrl.text,
                            code: codeCtrl.text,
                            newPassword: newPwCtrl.text,
                            captchaToken: captchaToken ?? captchaController.token,
                            captchaCode: captchaCtrl.text,
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (context.mounted) {
                            CelstToast.show(context, '密码已重置，所有设备（含网页端）的旧登录态已退出，请重新登录');
                          }
                        } on AuthApiException catch (e) {
                          if (e.requireHumanVerify && ctx.mounted) {
                            final token = await showHumanVerifyDialog(
                              ctx,
                              authController: authController,
                              purpose: 'reset_password',
                              riskSummary: e.riskSummary,
                              initialChallenge: e.humanChallenge,
                            );
                            if (token != null && token.isNotEmpty) {
                              try {
                                await authController.resetPassword(
                                  email: emailCtrl.text,
                                  code: codeCtrl.text,
                                  newPassword: newPwCtrl.text,
                                  captchaToken: captchaToken ?? captchaController.token,
                                  captchaCode: captchaCtrl.text,
                                  humanToken: token,
                                );
                                if (ctx.mounted) Navigator.of(ctx).pop();
                                if (context.mounted) {
                                  CelstToast.show(context, '密码已重置，所有设备（含网页端）的旧登录态已退出，请重新登录');
                                }
                                return;
                              } on AuthApiException catch (e2) {
                                setLocal(() {
                                  submitting = false;
                                  err = e2.message;
                                });
                                return;
                              }
                            }
                          }
                          setLocal(() {
                            submitting = false;
                            err = e.message;
                          });
                        }
                      },
              ),
            ],
          );
        },
      ),
    );
    emailCtrl.dispose();
    codeCtrl.dispose();
    newPwCtrl.dispose();
    captchaCtrl.dispose();
  }

  Future<void> _openAvatarDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    final hasCustomAvatar =
        (user.avatarUrl != null && user.avatarUrl!.isNotEmpty) ||
            (authController.avatarBytes?.isNotEmpty == true);
    final action = await showDialog<String>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('修改头像', style: IosText.headline(color: p.label)),
          content: hasCustomAvatar
              ? TextButton.icon(
                  onPressed: () => Navigator.of(ctx).pop('reset'),
                  style: TextButton.styleFrom(
                    foregroundColor: p.red,
                    minimumSize: const Size(44, 40),
                  ),
                  icon: Icon(Icons.restore_rounded, size: 17, color: p.red),
                  label: const Text('恢复默认首字母头像'),
                )
              : null,
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(),
            ),
            CelstAlertAction(
              label: const Text('上传头像'),
              isDefault: true,
              onPressed: () => Navigator.of(ctx).pop('upload'),
            ),
          ],
        );
      },
    );
    if (!context.mounted) return;
    if (action == 'upload') {
      try {
        final file = await FilePicker.pickFile(type: FileType.image);
        if (file == null) return;
        final rawBytes = await file.readAsBytes();
        if (rawBytes.isEmpty) return;
        if (!context.mounted) return;
        final editedBytes = await showDialog<Uint8List>(
          context: context,
          barrierDismissible: false,
          builder: (_) => _AvatarEditorDialog(sourceBytes: rawBytes),
        );
        if (editedBytes == null || editedBytes.isEmpty) return;
        await authController.uploadAvatar(editedBytes);
        if (context.mounted) {
          CelstToast.show(context, '头像已更新');
        }
      } on AuthApiException catch (e) {
        if (context.mounted) {
          CelstToast.show(context, e.message);
        }
      } catch (_) {
        if (context.mounted) {
          CelstToast.show(context, '选择或上传头像失败');
        }
      }
    } else if (action == 'reset') {
      try {
        await authController.removeAvatar();
        if (context.mounted) {
          CelstToast.show(context, '已恢复默认首字母头像');
        }
      } on AuthApiException catch (e) {
        if (context.mounted) {
          CelstToast.show(context, e.message);
        }
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final maxW = desktop ? 720.0 : 520.0;
    final safeBottom = MediaQuery.paddingOf(context).bottom;

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: Column(
        children: [
          const AccountSubpageHeader(title: '账号与安全'),
          Expanded(
            child: AnimatedBuilder(
              animation: authController,
              builder: (context, _) {
                final user = authController.user;
                return ScrollConfiguration(
                  behavior: ScrollConfiguration.of(context)
                      .copyWith(scrollbars: false),
                  child: SingleChildScrollView(
                    physics: const BouncingScrollPhysics(),
                    padding: EdgeInsets.fromLTRB(
                      desktop ? 24 : 16,
                      16,
                      desktop ? 24 : 16,
                      safeBottom + 28,
                    ),
                    child: Align(
                      alignment: Alignment.topCenter,
                      child: ConstrainedBox(
                        constraints: BoxConstraints(maxWidth: maxW),
                        child: CelstGroupedList(
                          children: [
                            CelstGroupedRow(
                              icon: Icons.add_a_photo_rounded,
                              iconBg: p.pink,
                              title: '修改头像',
                              trailing: ClipRRect(
                                borderRadius: BorderRadius.circular(14),
                                child: SizedBox(
                                  width: 28,
                                  height: 28,
                                  child: authController.avatarBytes != null
                                      ? Image.memory(
                                          authController.avatarBytes!,
                                          key: ValueKey(
                                            'sec-av-${authController.avatarRevision}',
                                          ),
                                          fit: BoxFit.cover,
                                        )
                                      : (user?.avatarUrl?.isNotEmpty == true
                                          ? Image.network(
                                              authController.resolveAvatarUrl(
                                                    user!.avatarUrl,
                                                  ) ??
                                                  '',
                                              key: ValueKey(
                                                'sec-av-net-${user.avatarUrl}-${authController.avatarRevision}',
                                              ),
                                              fit: BoxFit.cover,
                                              errorBuilder: (_, __, ___) =>
                                                  Center(
                                                child: Text(
                                                  user.avatarInitial,
                                                  style: IosText.caption2(
                                                    color: p.label,
                                                  ),
                                                ),
                                              ),
                                            )
                                          : Container(
                                              color: p.tertiaryFill,
                                              alignment: Alignment.center,
                                              child: Text(
                                                user?.avatarInitial ?? '?',
                                                style: IosText.caption2(
                                                  color: p.label,
                                                ),
                                              ),
                                            )),
                                ),
                              ),
                              showChevron: true,
                              onTap: () => _openAvatarDialog(context),
                            ),
                            CelstGroupedRow(
                              icon: Icons.badge_rounded,
                              iconBg: p.teal,
                              title: '修改昵称',
                              trailing: Text(
                                user?.username ?? '',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.subheadline(
                                  color: p.secondaryLabel,
                                ),
                              ),
                              showChevron: true,
                              onTap: () => _openChangeNicknameDialog(context),
                            ),
                            CelstGroupedRow(
                              icon: Icons.alternate_email_rounded,
                              iconBg: p.accent,
                              title: user?.hasEmail == true ? '换绑邮箱' : '绑定邮箱',
                              trailing: user?.isEmailInCooldown == true
                                  ? Text(
                                      '冷却中',
                                      style: IosText.footnote(
                                        color: p.secondaryLabel,
                                      ),
                                    )
                                  : null,
                              showChevron: true,
                              onTap: () => _openBindEmailDialog(context),
                            ),
                            if (user?.hasEmail == true)
                              CelstGroupedRow(
                                icon: Icons.link_off_rounded,
                                iconBg: p.orange,
                                title: '解绑邮箱',
                                showChevron: true,
                                onTap: () => _openUnbindEmailDialog(context),
                              ),
                            CelstGroupedRow(
                              icon: Icons.vpn_key_rounded,
                              iconBg: p.indigo,
                              title: '修改密码',
                              showChevron: true,
                              onTap: () => _openChangePasswordDialog(context),
                            ),
                            if (user?.hasEmail == true)
                              CelstGroupedRow(
                                icon: Icons.lock_reset_rounded,
                                iconBg: p.accent,
                                title: '找回密码',
                                showChevron: true,
                                onTap: () => _openResetPasswordByEmailDialog(context),
                              ),
                          ],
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

class _ChangeNicknameDialog extends StatefulWidget {
  final AuthController authController;
  final String currentUsername;

  const _ChangeNicknameDialog({
    required this.authController,
    required this.currentUsername,
  });

  @override
  State<_ChangeNicknameDialog> createState() => _ChangeNicknameDialogState();
}

class _ChangeNicknameDialogState extends State<_ChangeNicknameDialog> {
  late final TextEditingController _ctrl;
  String? _err;
  bool _submitting = false;

  @override
  void initState() {
    super.initState();
    _ctrl = TextEditingController(text: widget.currentUsername);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final nextName = _ctrl.text.trim();
    if (nextName.length < 2 || nextName.length > 24) {
      setState(() => _err = '昵称需为 2–24 个字符');
      return;
    }
    if (nextName == widget.currentUsername) {
      setState(() => _err = '新昵称与当前昵称相同');
      return;
    }
    setState(() {
      _submitting = true;
      _err = null;
    });
    try {
      await widget.authController.updateUsername(nextName);
      if (mounted) Navigator.of(context).pop(true);
    } on AuthApiException catch (e) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _err = e.message;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return CelstAlertDialog(
      title: Text('修改昵称', style: IosText.headline(color: p.label)),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _ctrl,
            maxLength: 24,
            autofocus: true,
            style: IosText.subheadline(color: p.label),
            decoration: celstGlassInputDecoration(
              p,
              labelText: '新昵称',
              counterText: '',
            ),
          ),
          if (_err != null) ...[
            const SizedBox(height: 8),
            Text(
              _err!,
              textAlign: TextAlign.center,
              style: IosText.caption1(color: p.red),
            ),
          ],
        ],
      ),
      actions: [
        CelstAlertAction(
          label: const Text('取消'),
          onPressed: () => Navigator.of(context).pop(false),
        ),
        CelstAlertAction(
          label: Text(_submitting ? '保存中' : '保存'),
          isDefault: true,
          onPressed: _submitting ? null : _submit,
        ),
      ],
    );
  }
}

class _DeleteAccountWarningDialog extends StatefulWidget {
  final UserAccount user;
  final String Function(int ts) formatDate;

  const _DeleteAccountWarningDialog({
    required this.user,
    required this.formatDate,
  });

  @override
  State<_DeleteAccountWarningDialog> createState() =>
      _DeleteAccountWarningDialogState();
}

class _DeleteAccountWarningDialogState
    extends State<_DeleteAccountWarningDialog> {
  bool _acknowledged = false;

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final user = widget.user;
    return CelstAlertDialog(
      maxWidth: desktop ? 404 : 344,
      centered: false,
      title: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            width: 48,
            height: 48,
            alignment: Alignment.center,
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.redBg,
              side: BorderSide(color: p.redBorder, width: 0.8),
            ),
            child: Icon(
              Icons.warning_amber_rounded,
              size: 26,
              color: p.red,
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          Text(
            '注销账号',
            textAlign: TextAlign.center,
            style: IosText.headline(color: p.label),
          ),
          const SizedBox(height: IosSpacing.s4),
          Text(
            '${user.username} · ID: ${user.userId}',
            textAlign: TextAlign.center,
            style: IosText.caption1(color: p.secondaryLabel).copyWith(
              fontFeatures: IosText.tabular,
            ),
          ),
        ],
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.all(IosSpacing.s12),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.redBg,
              side: BorderSide(color: p.redBorder, width: 0.8),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '此操作永久生效且不可撤销',
                  style: IosText.footnote(color: p.redText)
                      .copyWith(fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: IosSpacing.s8),
                for (final line in const [
                  '• 账号身份永久清除，注销后无法找回或恢复；',
                  '• 云端及本机模考历史记录、头像、AI 模拟卷记录与问题反馈工单将全部删除；',
                  '• 专属邀请码将立即失效；已绑定邮箱将永久加入黑名单，不可再用于注册或绑定；',
                  '• 若当前包含 Premium 权益，注销后将立即失效且不予恢复或退还。',
                ])
                  Padding(
                    padding: const EdgeInsets.only(bottom: 4),
                    child: Text(
                      line,
                      style: IosText.caption1(color: p.textBody)
                          .copyWith(height: 1.45),
                    ),
                  ),
              ],
            ),
          ),
          if (user.isProActive) ...[
            const SizedBox(height: IosSpacing.s8),
            Container(
              padding: const EdgeInsets.all(IosSpacing.s12),
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.sm,
                color: p.orangeBg,
                side: BorderSide(color: p.orangeBorder, width: 0.8),
              ),
              child: Text(
                '提醒：当前账号拥有${user.proPermanent || user.proExpiresAt == null ? ' Premium ' : '有效期至 ${widget.formatDate(user.proExpiresAt!)} 的 Premium '}权益，注销后将立即永久失效。',
                style: IosText.caption1(color: p.orangeText)
                    .copyWith(height: 1.45, fontFeatures: IosText.tabular),
              ),
            ),
          ],
          const SizedBox(height: IosSpacing.s8),
          InkWell(
            borderRadius: BorderRadius.circular(IosRadius.xs),
            onTap: () => setState(() => _acknowledged = !_acknowledged),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: IosSpacing.s44),
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: IosSpacing.s4,
                  vertical: IosSpacing.s8,
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    Icon(
                      _acknowledged
                          ? Icons.check_box_rounded
                          : Icons.check_box_outline_blank_rounded,
                      size: 20,
                      color: _acknowledged ? p.red : p.tertiaryLabel,
                    ),
                    const SizedBox(width: IosSpacing.s8),
                    Expanded(
                      child: Text(
                        '我已阅读并知晓上述风险，确认永久注销此账号',
                        style: IosText.footnote(color: p.label)
                            .copyWith(height: 1.35),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
      actions: [
        CelstAlertAction(
          label: const Text('取消'),
          isDefault: true,
          onPressed: () => Navigator.of(context).pop(false),
        ),
        CelstAlertAction(
          label: const Text('继续验证'),
          isDestructive: true,
          onPressed: _acknowledged
              ? () => Navigator.of(context).pop(true)
              : null,
        ),
      ],
    );
  }
}

class _DeleteAccountVerifyDialog extends StatefulWidget {
  final AuthController authController;
  final UserAccount user;

  const _DeleteAccountVerifyDialog({
    required this.authController,
    required this.user,
  });

  @override
  State<_DeleteAccountVerifyDialog> createState() =>
      _DeleteAccountVerifyDialogState();
}

class _DeleteAccountVerifyDialogState
    extends State<_DeleteAccountVerifyDialog> {
  final TextEditingController _pwCtrl = TextEditingController();
  final TextEditingController _codeCtrl = TextEditingController();
  String? _err;
  String? _info;
  bool _submitting = false;

  bool get _canSubmit {
    if (_submitting) return false;
    if (_pwCtrl.text.isEmpty) return false;
    if (widget.user.hasEmail) {
      if (!RegExp(r'^\d{6}$').hasMatch(_codeCtrl.text.trim())) {
        return false;
      }
    }
    return true;
  }

  @override
  void dispose() {
    _pwCtrl.dispose();
    _codeCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_canSubmit) return;
    setState(() {
      _submitting = true;
      _err = null;
    });
    try {
      await widget.authController.deleteAccount(
        password: _pwCtrl.text,
        emailCode: widget.user.hasEmail ? _codeCtrl.text.trim() : null,
      );
      if (mounted) Navigator.of(context).pop(true);
      CelstToast.show(context, '账号已永久注销');
    } on AuthApiException catch (e) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _err = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _err = '注销失败，请稍后重试';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final user = widget.user;
    return CelstAlertDialog(
      maxWidth: desktop ? 404 : 344,
      centered: false,
      title: Text(
        '验证身份以注销账号',
        textAlign: TextAlign.center,
        style: IosText.headline(color: p.label),
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.all(IosSpacing.s12),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.redBg,
              side: BorderSide(color: p.redBorder, width: 0.8),
            ),
            child: Text(
              '最后一步：验证通过后，账号 ${user.username}（ID: ${user.userId}）将被立即永久删除且无法恢复。',
              style: IosText.caption1(color: p.redText)
                  .copyWith(height: 1.45, fontFeatures: IosText.tabular),
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          TextField(
            controller: _pwCtrl,
            obscureText: true,
            autofocus: true,
            onChanged: (_) => setState(() {}),
            style: IosText.subheadline(color: p.label),
            decoration: celstGlassInputDecoration(p, labelText: '当前登录密码'),
          ),
          if (user.hasEmail) ...[
            const SizedBox(height: IosSpacing.s12),
            Container(
              padding: const EdgeInsets.symmetric(
                horizontal: IosSpacing.s12,
                vertical: IosSpacing.s8,
              ),
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.sm,
                color: p.tertiaryFill,
                side: BorderSide(color: p.borderSubtle, width: 0.6),
              ),
              child: Row(
                children: [
                  Icon(
                    Icons.mail_outline_rounded,
                    size: 16,
                    color: p.secondaryLabel,
                  ),
                  const SizedBox(width: IosSpacing.s8),
                  Expanded(
                    child: Text(
                      '已绑定邮箱：${user.email}',
                      style: IosText.caption1(color: p.secondaryLabel),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: IosSpacing.s8),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _codeCtrl,
                    keyboardType: TextInputType.number,
                    maxLength: 6,
                    onChanged: (_) => setState(() {}),
                    style: IosText.subheadline(color: p.label),
                    decoration: celstGlassInputDecoration(
                      p,
                      labelText: '6 位邮箱验证码',
                      counterText: '',
                    ),
                  ),
                ),
                const SizedBox(width: IosSpacing.s8),
                VerificationCodeButton(
                  authController: widget.authController,
                  purpose: 'delete_account',
                  emailProvider: () => widget.user.email!,
                  onBeforeSend: () => setState(() {
                    _err = null;
                    _info = null;
                  }),
                  onSent: (cooldown) => setState(() {
                    _err = null;
                    _info = '验证码已发送至绑定邮箱（${cooldown}s 后可重发）';
                  }),
                  onError: (msg) => setState(() {
                    _info = null;
                    _err = msg;
                  }),
                ),
              ],
            ),
          ],
          if (_info != null) ...[
            const SizedBox(height: IosSpacing.s8),
            Text(
              _info!,
              textAlign: TextAlign.center,
              style: IosText.caption1(color: p.greenText),
            ),
          ],
          if (_err != null) ...[
            const SizedBox(height: IosSpacing.s8),
            Text(
              _err!,
              textAlign: TextAlign.center,
              style: IosText.caption1(color: p.red),
            ),
          ],
        ],
      ),
      actions: [
        CelstAlertAction(
          label: const Text('取消'),
          isDefault: true,
          onPressed: _submitting
              ? null
              : () => Navigator.of(context).pop(false),
        ),
        CelstAlertAction(
          label: Text(_submitting ? '注销中…' : '确认永久注销'),
          isDestructive: true,
          onPressed: _canSubmit ? _submit : null,
        ),
      ],
    );
  }
}

class _UnbindEmailDialog extends StatefulWidget {
  final AuthController authController;
  final UserAccount user;

  const _UnbindEmailDialog({
    required this.authController,
    required this.user,
  });

  @override
  State<_UnbindEmailDialog> createState() => _UnbindEmailDialogState();
}

class _UnbindEmailDialogState extends State<_UnbindEmailDialog> {
  final TextEditingController _codeCtrl = TextEditingController();
  String? _err;
  String? _info;
  bool _submitting = false;

  bool get _canSubmit =>
      !_submitting && RegExp(r'^\d{6}$').hasMatch(_codeCtrl.text.trim());

  @override
  void dispose() {
    _codeCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_canSubmit) return;
    setState(() {
      _submitting = true;
      _err = null;
      _info = null;
    });
    try {
      await widget.authController.unbindEmail(code: _codeCtrl.text.trim());
      if (mounted) Navigator.of(context).pop(true);
    } on AuthApiException catch (e) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _err = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _submitting = false;
          _err = '解绑失败，请稍后重试';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final user = widget.user;
    return CelstAlertDialog(
      maxWidth: desktop ? 404 : 344,
      centered: false,
      title: Text(
        '解绑邮箱',
        textAlign: TextAlign.center,
        style: IosText.headline(color: p.label),
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.all(IosSpacing.s12),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: (user.isEmailInCooldown &&
                      user.emailRebindAvailableAt != null)
                  ? p.redBg
                  : p.orangeBg,
              side: BorderSide(
                color: (user.isEmailInCooldown &&
                        user.emailRebindAvailableAt != null)
                    ? p.redBorder
                    : p.orangeBorder,
                width: 0.8,
              ),
            ),
            child: Text(
              (user.isEmailInCooldown && user.emailRebindAvailableAt != null)
                  ? '当前处于 15 天邮箱冷却期：解绑后在 ${_formatEmailCooldownDate(user.emailRebindAvailableAt!)} 前将无法重新绑定任何邮箱，也无法通过邮箱登录或找回密码。你的账号、成绩记录与 Premium 权益不受影响。'
                  : '解绑后将无法使用此邮箱登录或找回密码；若忘记密码，将无法通过邮箱重置。你的账号、成绩记录与 Premium 权益不受影响。',
              style: IosText.caption1(
                color: (user.isEmailInCooldown &&
                        user.emailRebindAvailableAt != null)
                    ? p.redText
                    : p.orangeText,
              ).copyWith(height: 1.45),
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          Container(
            padding: const EdgeInsets.symmetric(
              horizontal: IosSpacing.s12,
              vertical: IosSpacing.s8,
            ),
            decoration: CelstShape.squircleDecoration(
              radius: IosRadius.sm,
              color: p.tertiaryFill,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            child: Row(
              children: [
                Icon(
                  Icons.mail_outline_rounded,
                  size: 16,
                  color: p.secondaryLabel,
                ),
                const SizedBox(width: IosSpacing.s8),
                Expanded(
                  child: Text(
                    '当前绑定邮箱：${user.email}',
                    style: IosText.caption1(color: p.secondaryLabel),
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: IosSpacing.s8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _codeCtrl,
                  keyboardType: TextInputType.number,
                  maxLength: 6,
                  onChanged: (_) => setState(() {}),
                  style: IosText.subheadline(color: p.label),
                  decoration: celstGlassInputDecoration(
                    p,
                    labelText: '6 位解绑验证码',
                    counterText: '',
                  ),
                ),
              ),
              const SizedBox(width: IosSpacing.s8),
              VerificationCodeButton(
                authController: widget.authController,
                purpose: 'unbind_email',
                emailProvider: () => widget.user.email!,
                onBeforeSend: () => setState(() {
                  _err = null;
                  _info = null;
                }),
                onSent: (cooldown) => setState(() {
                  _err = null;
                  _info = '解绑验证码已发送至当前绑定邮箱（${cooldown}s 后可重发）';
                }),
                onError: (msg) => setState(() {
                  _info = null;
                  _err = msg;
                }),
              ),
            ],
          ),
          if (_info != null) ...[
            const SizedBox(height: IosSpacing.s8),
            Text(
              _info!,
              textAlign: TextAlign.center,
              style: IosText.caption1(color: p.greenText),
            ),
          ],
          if (_err != null) ...[
            const SizedBox(height: IosSpacing.s8),
            Text(
              _err!,
              textAlign: TextAlign.center,
              style: IosText.caption1(color: p.red),
            ),
          ],
        ],
      ),
      actions: [
        CelstAlertAction(
          label: const Text('取消'),
          isDefault: true,
          onPressed: _submitting
              ? null
              : () => Navigator.of(context).pop(false),
        ),
        CelstAlertAction(
          label: Text(_submitting ? '解绑中…' : '确认解绑'),
          isDestructive: true,
          onPressed: _canSubmit ? _submit : null,
        ),
      ],
    );
  }
}

class _AvatarEditorDialog extends StatefulWidget {
  final Uint8List sourceBytes;

  const _AvatarEditorDialog({required this.sourceBytes});

  @override
  State<_AvatarEditorDialog> createState() => _AvatarEditorDialogState();
}

class _AvatarEditorDialogState extends State<_AvatarEditorDialog> {
  ui.Image? _decoded;
  double _scale = 1.0;
  int _quarterTurns = 0;
  Offset _pan = Offset.zero;
  bool _exporting = false;
  String? _err;

  @override
  void initState() {
    super.initState();
    _decode();
  }

  Future<void> _decode() async {
    try {
      final codec = await ui.instantiateImageCodec(widget.sourceBytes);
      final frame = await codec.getNextFrame();
      if (!mounted) {
        frame.image.dispose();
        return;
      }
      setState(() => _decoded = frame.image);
    } catch (_) {
      if (mounted) {
        setState(() => _err = '无法解码所选图片，请换一张 PNG/JPG');
      }
    }
  }

  @override
  void dispose() {
    _decoded?.dispose();
    super.dispose();
  }

  Future<void> _exportAndPop() async {
    final img = _decoded;
    if (img == null || _exporting) return;
    setState(() => _exporting = true);
    try {
      const size = 256.0;
      final recorder = ui.PictureRecorder();
      final canvas = Canvas(recorder, const Rect.fromLTWH(0, 0, size, size));
      canvas.clipRect(const Rect.fromLTWH(0, 0, size, size));
      final w = img.width.toDouble();
      final h = img.height.toDouble();
      final rotOdd = _quarterTurns.isOdd;
      final effW = rotOdd ? h : w;
      final effH = rotOdd ? w : h;
      final coverScale = (size / effW) > (size / effH) ? (size / effW) : (size / effH);
      final totalScale = coverScale * _scale;
      canvas.translate(size / 2 + _pan.dx * (size / 220.0), size / 2 + _pan.dy * (size / 220.0));
      canvas.rotate(_quarterTurns * 3.141592653589793 / 2.0);
      canvas.scale(totalScale, totalScale);
      canvas.drawImage(
        img,
        Offset(-w / 2, -h / 2),
        Paint()..filterQuality = FilterQuality.high,
      );
      final picture = recorder.endRecording();
      final outImg = await picture.toImage(256, 256);
      final bd = await outImg.toByteData(format: ui.ImageByteFormat.png);
      outImg.dispose();
      picture.dispose();
      if (bd == null) {
        if (mounted) setState(() { _exporting = false; _err = '裁剪失败'; });
        return;
      }
      if (mounted) Navigator.of(context).pop(bd.buffer.asUint8List());
    } catch (_) {
      if (mounted) setState(() { _exporting = false; _err = '裁剪失败，请重试'; });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return CelstAlertDialog(
      maxWidth: 340,
      centered: false,
      title: Text('编辑头像', textAlign: TextAlign.center, style: IosText.headline(color: p.label)),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (_err != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 20),
              child: Text(_err!, style: IosText.footnote(color: p.red)),
            )
          else if (_decoded == null)
            const SizedBox(
              height: 220,
              child: Center(child: CircularProgressIndicator()),
            )
          else ...[
            GestureDetector(
              onPanUpdate: (d) => setState(() => _pan += d.delta),
              child: ClipOval(
                child: Container(
                  width: 220,
                  height: 220,
                  color: p.tertiaryFill,
                  child: ClipRect(
                    child: OverflowBox(
                      maxWidth: 1200,
                      maxHeight: 1200,
                      child: Transform.translate(
                        offset: _pan,
                        child: Transform.rotate(
                          angle: _quarterTurns * 3.141592653589793 / 2.0,
                          child: Transform.scale(
                            scale: _scale,
                            child: RawImage(
                              image: _decoded,
                              width: _decoded!.width >= _decoded!.height
                                  ? 220 * (_decoded!.width / _decoded!.height)
                                  : 220,
                              height: _decoded!.height >= _decoded!.width
                                  ? 220 * (_decoded!.height / _decoded!.width)
                                  : 220,
                              fit: BoxFit.cover,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(height: IosSpacing.s12),
            Row(
              children: [
                Icon(Icons.zoom_out_rounded, size: 18, color: p.secondaryLabel),
                Expanded(
                  child: Slider(
                    value: _scale,
                    min: 1.0,
                    max: 3.0,
                    onChanged: (v) => setState(() => _scale = v),
                  ),
                ),
                Icon(Icons.zoom_in_rounded, size: 18, color: p.secondaryLabel),
                IconButton(
                  tooltip: '旋转 90°',
                  icon: Icon(Icons.rotate_right_rounded, size: 20, color: p.accent),
                  onPressed: () => setState(() => _quarterTurns = (_quarterTurns + 1) % 4),
                ),
              ],
            ),
          ],
        ],
      ),
      actions: [
        CelstAlertAction(
          label: const Text('取消'),
          onPressed: _exporting ? null : () => Navigator.of(context).pop(),
        ),
        CelstAlertAction(
          label: Text(_exporting ? '上传中…' : '确认上传'),
          isDefault: true,
          onPressed: (_decoded == null || _exporting) ? null : _exportAndPop,
        ),
      ],
    );
  }
}
