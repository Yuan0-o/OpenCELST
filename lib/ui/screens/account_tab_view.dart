import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import '../widgets/pro_redeem_dialog.dart';
import '../widgets/tab_hero_card.dart';
import '../widgets/verification_code_button.dart';
import 'issue_screen.dart';

class AccountTabView extends StatelessWidget {
  final AuthController authController;
  final ScrollController? scrollController;

  const AccountTabView({
    super.key,
    required this.authController,
    this.scrollController,
  });

  String _formatDate(int ts) {
    final dt = DateTime.fromMillisecondsSinceEpoch(ts * 1000).toLocal();
    return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
  }

  Future<void> _onAvatarTap(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    final action = await showDialog<String>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('头像设置', style: IosText.headline(color: p.label)),
          content: Text(
            '支持 PNG、JPEG 或 WebP（不超过 2 MB）。',
            textAlign: TextAlign.center,
            style: IosText.footnote(color: p.secondaryLabel),
          ),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(),
            ),
            if (user.avatarUrl != null && user.avatarUrl!.isNotEmpty)
              CelstAlertAction(
                label: const Text('恢复首字母'),
                isDestructive: true,
                onPressed: () => Navigator.of(ctx).pop('reset'),
              ),
            CelstAlertAction(
              label: const Text('上传新头像'),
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
    final ctrl = TextEditingController(text: user.username);
    String? err;
    bool submitting = false;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            title: Text('修改昵称', style: IosText.headline(color: p.label)),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '2–24 个字符，支持中英文、数字、空格、下划线、短横线与点号。',
                  textAlign: TextAlign.center,
                  style: IosText.caption1(color: p.secondaryLabel),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: ctrl,
                  maxLength: 24,
                  autofocus: true,
                  style: IosText.subheadline(color: p.label),
                  decoration: const InputDecoration(
                    labelText: '新昵称',
                    counterText: '',
                    border: OutlineInputBorder(),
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
                label: Text(submitting ? '保存中' : '保存'),
                isDefault: true,
                onPressed: submitting
                    ? () {}
                    : () async {
                        final nextName = ctrl.text.trim();
                        if (nextName.length < 2 || nextName.length > 24) {
                          setLocal(() => err = '昵称需为 2–24 个字符');
                          return;
                        }
                        if (nextName == user.username) {
                          setLocal(() => err = '新昵称与当前昵称相同');
                          return;
                        }
                        setLocal(() {
                          submitting = true;
                          err = null;
                        });
                        try {
                          await authController.updateUsername(nextName);
                          if (ctx.mounted) Navigator.of(ctx).pop();
                          if (context.mounted) {
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(content: Text('昵称已更新')),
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
    ctrl.dispose();
  }

  Future<void> _openBindEmailDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    if (user.hasEmail && !user.canRebindEmail && user.emailRebindAvailableAt != null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('邮箱每 15 天可换绑一次（${_formatDate(user.emailRebindAvailableAt!)} 后可操作）'),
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
            title: Text(user.hasEmail ? '换绑邮箱' : '绑定邮箱', style: IosText.headline(color: p.label)),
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
                  decoration: const InputDecoration(labelText: '邮箱地址', border: OutlineInputBorder()),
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
                        decoration: const InputDecoration(
                          labelText: '6 位验证码',
                          counterText: '',
                          border: OutlineInputBorder(),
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
                  Text(info!, textAlign: TextAlign.center, style: IosText.caption1(color: p.greenText)),
                ],
                if (err != null) ...[
                  const SizedBox(height: 8),
                  Text(err!, textAlign: TextAlign.center, style: IosText.caption1(color: p.red)),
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
                    ? () {}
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

  Future<void> _openChangePasswordDialog(BuildContext context) async {
    final user = authController.user;
    if (user == null) return;
    if (!user.canChangePassword && user.passwordChangeAvailableAt != null) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('密码每 7 天可修改一次（${_formatDate(user.passwordChangeAvailableAt!)} 后可操作）'),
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
                  decoration: const InputDecoration(labelText: '原密码', border: OutlineInputBorder()),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: newCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: '新密码（6–72 位）', border: OutlineInputBorder()),
                ),
                const SizedBox(height: 8),
                TextField(
                  controller: confirmCtrl,
                  obscureText: true,
                  decoration: const InputDecoration(labelText: '确认新密码', border: OutlineInputBorder()),
                ),
                if (err != null) ...[
                  const SizedBox(height: 8),
                  Text(err!, textAlign: TextAlign.center, style: IosText.caption1(color: p.red)),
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
                    ? () {}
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

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final desktop = isDesktopLandscape(context);
    final controller = ThemeControllerScope.maybeOf(context);
    final currentMode =
        controller?.mode ?? (p.isDark ? ThemeMode.dark : ThemeMode.light);

    return AnimatedBuilder(
      animation: authController,
      builder: (context, _) {
        final user = authController.user;
        final avatarUrl = user?.avatarUrl;
        return ScrollConfiguration(
          behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
          child: SingleChildScrollView(
            controller: scrollController,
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
                        image: (avatarUrl != null && avatarUrl.isNotEmpty)
                            ? NetworkImage(avatarUrl)
                            : null,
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
                          : (user.proPermanent
                              ? '永久 Pro'
                              : (user.isProActive ? 'Pro' : '免费版')),
                      subtitle: user != null
                          ? 'ID: ${user.userId} · ${user.hasEmail ? user.email : '未绑定邮箱'}'
                          : '未登录',
                    ),
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      header: '账号与安全',
                      children: [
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
                        CelstGroupedRow(
                          icon: Icons.lock_outline_rounded,
                          iconBg: p.indigo,
                          title: '修改密码',
                          subtitle: user != null && !user.canChangePassword
                              ? '${_formatDate(user.passwordChangeAvailableAt!)} 后可再次修改'
                              : '每 7 天可修改一次',
                          showChevron: true,
                          onTap: () => _openChangePasswordDialog(context),
                        ),
                      ],
                    ),
                    if (user != null) ...[
                      SizedBox(height: desktop ? 16 : 14),
                      CelstGroupedList(
                        header: '会员与权益',
                        children: [
                          CelstGroupedRow(
                            icon: Icons.workspace_premium_rounded,
                            iconBg: user.isProActive ? p.orange : p.secondaryLabel,
                            title: user.proPermanent
                                ? 'OpenCELST 永久 Pro'
                                : (user.isProActive
                                    ? 'OpenCELST Pro'
                                    : (user.proStatus == 'expired'
                                        ? 'Pro 已到期'
                                        : '免费版账号')),
                            subtitle: user.proPermanent
                                ? '测试账号永久权益 · 全部真题 / 无限 AI 生卷与模考'
                                : (user.isProActive
                                    ? '有效期至 ${user.proExpiresAt != null ? _formatDate(user.proExpiresAt!) : '-'} · 全部权益已解锁'
                                    : '今日模考 ${user.quota.dailyExamUsed}/${user.quota.dailyExamLimit ?? 2} 次 · AI 生卷 ${user.quota.aiGenUsed}/${user.quota.aiGenLimit ?? 1} 次 · 限 26 年 A/B 卷'),
                            trailing: Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 9,
                                vertical: 3,
                              ),
                              decoration: BoxDecoration(
                                color: user.isProActive ? p.greenBg : p.orangeBg,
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
                                user.isProActive ? '已开通' : '去升级',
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
                            showChevron: !user.proPermanent,
                            onTap: user.proPermanent
                                ? null
                                : () => showProRedeemDialog(
                                      context,
                                      authController,
                                    ),
                          ),
                          if (!user.proPermanent)
                            CelstGroupedRow(
                              icon: Icons.confirmation_number_outlined,
                              iconBg: p.orange,
                              title: user.isProActive
                                  ? '使用兑换码续费 Pro'
                                  : '使用兑换码升级 Pro',
                              subtitle: '输入一次性 Pro 兑换码，按时长立即叠加权益',
                              showChevron: true,
                              onTap: () => showProRedeemDialog(
                                context,
                                authController,
                              ),
                            ),
                        ],
                      ),
                    ],
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      header: '反馈与支持',
                      children: [
                        CelstGroupedRow(
                          icon: Icons.forum_outlined,
                          iconBg: p.green,
                          title: '问题反馈',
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
                      ],
                    ),
                    SizedBox(height: desktop ? 16 : 14),
                    GlassSurface(
                      material: GlassMaterial.regular,
                      shape: CelstShape.squircle(
                        IosRadius.md,
                        side: BorderSide(color: p.borderSubtle, width: 0.6),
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
                              Container(
                                width: 30,
                                height: 30,
                                alignment: Alignment.center,
                                decoration: CelstShape.squircleDecoration(
                                  radius: IosRadius.xs,
                                  gradient: LinearGradient(
                                    begin: Alignment.topCenter,
                                    end: Alignment.bottomCenter,
                                    colors: [p.indigo, p.accent],
                                  ),
                                ),
                                child: const Icon(
                                  Icons.palette_rounded,
                                  size: 17,
                                  color: Colors.white,
                                ),
                              ),
                              const SizedBox(width: IosSpacing.s12),
                              Text(
                                '外观主题',
                                style: IosText.subheadline(color: p.label)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                              const Spacer(),
                              Text(
                                switch (currentMode) {
                                  ThemeMode.system => '跟随系统',
                                  ThemeMode.light => '浅色模式',
                                  ThemeMode.dark => '深色模式',
                                },
                                style: IosText.footnote(color: p.secondaryLabel),
                              ),
                            ],
                          ),
                          const SizedBox(height: IosSpacing.s12),
                          CelstSegmentedControl<ThemeMode>(
                            value: currentMode,
                            onChanged: controller == null
                                ? null
                                : (mode) => controller.setMode(mode),
                            segments: const [
                              CelstSegment(
                                value: ThemeMode.system,
                                label: '跟随系统',
                                icon: Icons.brightness_auto_rounded,
                              ),
                              CelstSegment(
                                value: ThemeMode.light,
                                label: '浅色',
                                icon: Icons.light_mode_rounded,
                              ),
                              CelstSegment(
                                value: ThemeMode.dark,
                                label: '深色',
                                icon: Icons.dark_mode_rounded,
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                    SizedBox(height: desktop ? 16 : 14),
                    CelstGroupedList(
                      children: [
                        CelstGroupedRow(
                          icon: Icons.logout_rounded,
                          iconBg: p.red,
                          title: '退出登录',
                          onTap: () => _confirmLogout(context),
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
