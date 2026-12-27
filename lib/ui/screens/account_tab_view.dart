import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/app_version.dart';
import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import '../widgets/tab_hero_card.dart';
import '../widgets/verification_code_button.dart';
import 'about_screen.dart';
import 'issue_screen.dart';
import 'pro_membership_page.dart';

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

  const AccountTabView({
    super.key,
    required this.authController,
    this.scrollController,
    this.isWebOverride,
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

  Future<void> _onAvatarTap(BuildContext context) async {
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
          title: Text('头像设置', style: IosText.headline(color: p.label)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '支持 PNG、JPEG 或 WebP（不超过 2 MB）。',
                textAlign: TextAlign.center,
                style: IosText.footnote(color: p.secondaryLabel),
              ),
              if (hasCustomAvatar) ...[
                const SizedBox(height: IosSpacing.s12),
                TextButton.icon(
                  onPressed: () => Navigator.of(ctx).pop('reset'),
                  style: TextButton.styleFrom(
                    foregroundColor: p.red,
                    minimumSize: const Size(44, 40),
                  ),
                  icon: Icon(Icons.restore_rounded, size: 17, color: p.red),
                  label: const Text('恢复默认首字母头像'),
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
        final bytes = await file.readAsBytes();
        if (bytes.isEmpty) return;
        await authController.uploadAvatar(bytes);
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('头像已更新')),
          );
        }
      } on AuthApiException catch (e) {
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text(e.message)),
          );
        }
      } catch (_) {
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('选择或上传头像失败')),
          );
        }
      }
    } else if (action == 'reset') {
      try {
        await authController.removeAvatar();
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('已恢复默认首字母头像')),
          );
        }
      } on AuthApiException catch (e) {
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text(e.message)),
          );
        }
      }
    }
  }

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
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('昵称已更新')),
      );
    }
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

  String _proSubtitle(UserAccount user) {
    if (user.isProActive) {
      if (user.proPermanent || user.proExpiresAt == null) {
        return 'Pro 权益生效中 · 查看会员状态与权益';
      }
      return 'Pro 权益生效中 · ${formatProRemaining(user.proExpiresAt!)}';
    }
    if (user.proStatus == 'expired') {
      return '已到期 · ¥12 续费至 2027.3.31';
    }
    return '解锁全部 48 套真题与无限 AI 模考 · ¥12 至 2027.3.31';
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
                        image: avatarImage,
                        initial: user?.avatarInitial,
                        seedKey: user?.userId,
                        onTap: () => _onAvatarTap(context),
                      ),
                      title: user?.username ?? '账号',
                      onTitleTap: user != null
                          ? () => _openChangeNicknameDialog(context)
                          : null,
                      showTitleEditIcon: user != null,
                      badge: user == null
                          ? null
                          : (user.isProActive ? 'Pro' : '免费版'),
                      subtitle: user != null
                          ? 'ID: ${user.userId} · ${user.hasEmail ? user.email : '未绑定邮箱'}'
                          : '未登录',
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
                            title: 'OpenCELST Pro',
                            subtitle: _proSubtitle(user),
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
                              child: Text(
                                user.isProActive ? '已开通' : '去开通',
                                style: IosText.caption2(
                                  color: user.isProActive
                                      ? p.greenText
                                      : p.orangeText,
                                ).copyWith(
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: IosText.tabular,
                                ),
                              ),
                            ),
                            showChevron: true,
                            onTap: () {
                              Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => ProMembershipPage(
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
                          icon: Icons.verified_user_outlined,
                          iconBg: p.indigo,
                          title: '账号与安全',
                          subtitle: '昵称、绑定邮箱与登录密码',
                          showChevron: true,
                          onTap: () {
                            Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => AccountSecurityPage(
                                  authController: authController,
                                ),
                              ),
                            );
                          },
                        ),
                        CelstGroupedRow(
                          icon: Icons.forum_outlined,
                          iconBg: p.green,
                          title: '反馈与支持',
                          subtitle: '提交工单或查看官方回复',
                          showChevron: true,
                          onTap: () {
                            Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => IssueScreen(
                                  authController: authController,
                                ),
                              ),
                            );
                          },
                        ),
                        if (!_isWeb)
                          CelstGroupedRow(
                            icon: Icons.info_outline_rounded,
                            iconBg: p.teal,
                            title: '关于 OpenCELST',
                            subtitle: '版本信息与检查更新',
                            trailing: Text(
                              'v$kAppVersion',
                              style: IosText.caption1(color: p.secondaryLabel)
                                  .copyWith(fontFeatures: IosText.tabular),
                            ),
                            showChevron: true,
                            onTap: () {
                              Navigator.of(context).push(
                                MaterialPageRoute<void>(
                                  builder: (_) => AboutScreen(
                                    authController: authController,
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
                      footer: user != null
                          ? '注销后账号、云端与本地成绩记录及 Pro 权益将被永久清除且无法恢复。'
                          : null,
                      children: [
                        CelstGroupedRow(
                          icon: Icons.logout_rounded,
                          iconBg: p.orange,
                          title: '退出登录',
                          onTap: () => _confirmLogout(context),
                        ),
                        if (user != null)
                          CelstGroupedRow(
                            icon: Icons.person_remove_outlined,
                            iconBg: p.red,
                            title: '注销账号',
                            subtitle: user.hasEmail
                                ? '需验证密码与已绑定邮箱'
                                : '需验证登录密码',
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
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('昵称已更新')),
      );
    }
  }

  Future<void> _openBindEmailDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    if (!user.canRebindEmail && user.emailRebindAvailableAt != null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            '邮箱每 15 天可换绑一次（${_formatAccountDate(user.emailRebindAvailableAt!)} 后可操作）',
          ),
        ),
      );
      return;
    }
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
              user.hasEmail ? '换绑邮箱' : '绑定邮箱',
              style: IosText.headline(color: p.label),
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '每个邮箱仅可对应一个账号与 ID；验证码将由 support@opencelst.cv 发送，30 分钟内有效，每 15 天可换绑一次。',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel),
                ),
                const SizedBox(height: 12),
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
                      purpose: 'bind_account',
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
                          await authController.bindEmail(
                            email: emailCtrl.text.trim(),
                            code: codeCtrl.text.trim(),
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (context.mounted) {
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(content: Text('邮箱绑定成功，已发送欢迎邮件')),
                            );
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
    final unbound = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _UnbindEmailDialog(
        authController: authController,
        user: user,
      ),
    );
    if (unbound == true && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('邮箱已解绑，已发送解绑安全通知')),
      );
    }
  }

  Future<void> _openChangePasswordDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    if (!user.canChangePassword && user.passwordChangeAvailableAt != null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            '密码每 7 天可修改一次（${_formatAccountDate(user.passwordChangeAvailableAt!)} 后可操作）',
          ),
        ),
      );
      return;
    }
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
                Text(
                  '需验证原密码，每 7 天仅可修改一次，且不能与原密码相同。',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel),
                ),
                const SizedBox(height: 12),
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
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(content: Text('密码已修改')),
                            );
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
    oldCtrl.dispose();
    newCtrl.dispose();
    confirmCtrl.dispose();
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
                          header: '资料与登录安全',
                          children: [
                            CelstGroupedRow(
                              icon: Icons.badge_outlined,
                              iconBg: p.teal,
                              title: '修改昵称',
                              subtitle: user?.username ?? '',
                              showChevron: true,
                              onTap: () => _openChangeNicknameDialog(context),
                            ),
                            CelstGroupedRow(
                              icon: Icons.mail_outline_rounded,
                              iconBg: p.accent,
                              title: user?.hasEmail == true ? '换绑邮箱' : '绑定邮箱',
                              subtitle: user?.hasEmail == true
                                  ? user!.email!
                                  : '未绑定（忘记密码将无法找回）',
                              showChevron: true,
                              onTap: () => _openBindEmailDialog(context),
                            ),
                            if (user?.hasEmail == true)
                              CelstGroupedRow(
                                icon: Icons.link_off_rounded,
                                iconBg: p.orange,
                                title: '解绑邮箱',
                                subtitle: '解绑需验证当前绑定邮箱',
                                showChevron: true,
                                onTap: () => _openUnbindEmailDialog(context),
                              ),
                            CelstGroupedRow(
                              icon: Icons.lock_outline_rounded,
                              iconBg: p.indigo,
                              title: '修改密码',
                              subtitle: user != null && !user.canChangePassword
                                  ? '${_formatAccountDate(user.passwordChangeAvailableAt!)} 后可再次修改'
                                  : '每 7 天可修改一次',
                              showChevron: true,
                              onTap: () => _openChangePasswordDialog(context),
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
          Text(
            '2–24 个字符，区分大小写，支持中英文、数字、空格、下划线、短横线与点号。',
            textAlign: TextAlign.center,
            style: IosText.caption1(color: p.secondaryLabel),
          ),
          const SizedBox(height: 12),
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
                  '• 已绑定邮箱与昵称将解除绑定并释放；',
                  '• 若当前包含 Pro 权益，注销后将立即失效且不予恢复或退还。',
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
                '提醒：当前账号拥有${user.proPermanent || user.proExpiresAt == null ? ' Pro ' : '有效期至 ${widget.formatDate(user.proExpiresAt!)} 的 Pro '}权益，注销后将立即永久失效。',
                style: IosText.caption1(color: p.orangeText)
                    .copyWith(height: 1.45, fontFeatures: IosText.tabular),
              ),
            ),
          ],
          const SizedBox(height: IosSpacing.s12),
          Text(
            user.hasEmail
                ? '下一步将自动发送确认邮件至已绑定邮箱（${user.email}），需同时验证密码、邮箱与 6 位验证码。'
                : '下一步需验证当前登录密码以确认本人操作。',
            style: IosText.caption1(color: p.secondaryLabel)
                .copyWith(height: 1.45),
          ),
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
  final TextEditingController _emailCtrl = TextEditingController();
  final TextEditingController _codeCtrl = TextEditingController();
  String? _err;
  String? _info;
  bool _submitting = false;

  bool get _emailMatches {
    if (!widget.user.hasEmail) return true;
    return _emailCtrl.text.trim().toLowerCase() ==
        widget.user.email!.trim().toLowerCase();
  }

  bool get _canSubmit {
    if (_submitting) return false;
    if (_pwCtrl.text.isEmpty) return false;
    if (widget.user.hasEmail) {
      if (!_emailMatches) return false;
      if (!RegExp(r'^\d{6}$').hasMatch(_codeCtrl.text.trim())) {
        return false;
      }
    }
    return true;
  }

  @override
  void initState() {
    super.initState();
    if (widget.user.hasEmail &&
        widget.authController.emailCodeCooldownRemaining('delete_account') ==
            0) {
      unawaited(_autoSendVerificationCode());
    }
  }

  Future<void> _autoSendVerificationCode() async {
    final email = widget.user.email;
    if (email == null || email.trim().isEmpty) return;
    try {
      final cooldown = await widget.authController.sendEmailCode(
        email: email,
        purpose: 'delete_account',
      );
      if (mounted) {
        setState(() {
          _info = '确认邮件已自动发送至绑定邮箱（${cooldown}s 后可重发）';
          _err = null;
        });
      }
    } on AuthApiException catch (e) {
      if (mounted) {
        setState(() {
          _info = null;
          _err = e.message;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _info = null;
          _err = '自动发送验证码失败，请点击「发送验证码」重试';
        });
      }
    }
  }

  @override
  void dispose() {
    _pwCtrl.dispose();
    _emailCtrl.dispose();
    _codeCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_canSubmit) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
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
      messenger?.showSnackBar(
        const SnackBar(content: Text('账号已永久注销')),
      );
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
            TextField(
              controller: _emailCtrl,
              keyboardType: TextInputType.emailAddress,
              onChanged: (_) => setState(() {}),
              style: IosText.subheadline(color: p.label),
              decoration: celstGlassInputDecoration(
                p,
                labelText: '确认已绑定邮箱',
                hintText: user.email,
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
              color: p.orangeBg,
              side: BorderSide(color: p.orangeBorder, width: 0.8),
            ),
            child: Text(
              '解绑后将无法使用此邮箱登录或找回密码；若忘记密码，将无法通过邮箱重置。你的账号、成绩记录与 Pro 权益不受影响。',
              style: IosText.caption1(color: p.orangeText)
                  .copyWith(height: 1.45),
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
