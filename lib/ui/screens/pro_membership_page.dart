import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/pro_redeem_dialog.dart';

/// Shared formatter for remaining Pro duration.
String formatProRemaining(int expiresAtTs) {
  final nowSec = DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final diff = expiresAtTs - nowSec;
  if (diff <= 0) return '已到期';
  final days = diff ~/ 86400;
  final hours = (diff % 86400 + 3599) ~/ 3600;
  if (days >= 1) return '剩余 $days 天';
  if (hours >= 1) return '剩余 $hours 小时';
  return '剩余不到 1 小时';
}

String _formatDate(int ts) {
  final dt = DateTime.fromMillisecondsSinceEpoch(ts * 1000).toLocal();
  return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
}

/// Shared frosted-glass navigation header for Account secondary pages.
class AccountSubpageHeader extends StatelessWidget {
  final String title;
  final Widget? trailing;

  const AccountSubpageHeader({
    super.key,
    required this.title,
    this.trailing,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final safeTop = MediaQuery.paddingOf(context).top;
    return GlassSurface(
      material: GlassMaterial.chrome,
      shape: const RoundedRectangleBorder(),
      elevated: false,
      padding: EdgeInsets.fromLTRB(8, safeTop + 6, 12, 8),
      child: SizedBox(
        height: IosSpacing.s44,
        child: Row(
          children: [
            SizedBox(
              width: IosSpacing.s44,
              height: IosSpacing.s44,
              child: IconButton(
                tooltip: '返回',
                onPressed: () => Navigator.of(context).maybePop(),
                icon: Icon(
                  Icons.arrow_back_ios_new_rounded,
                  size: 19,
                  color: p.accent,
                ),
              ),
            ),
            Expanded(
              child: Text(
                title,
                textAlign: TextAlign.center,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: IosText.headline(color: p.label),
              ),
            ),
            SizedBox(
              width: IosSpacing.s44,
              height: IosSpacing.s44,
              child: trailing ?? const SizedBox.shrink(),
            ),
          ],
        ),
      ),
    );
  }
}

/// Secondary page for OpenCELST Premium membership (free pitch + active status/remaining time).
class ProMembershipPage extends StatelessWidget {
  final AuthController authController;

  const ProMembershipPage({
    super.key,
    required this.authController,
  });

  Future<void> _copyContact(BuildContext context, String label, String value) async {
    await Clipboard.setData(ClipboardData(text: value));
    if (!context.mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('已复制$label：$value')),
    );
  }

  Widget _buildBenefitCard(CelstPalette p) {
    final items = <(IconData, Color, String)>[
      (
        Icons.library_books_rounded,
        p.accent,
        '全部 48 套历年真题与 .zip 导入',
      ),
      (
        Icons.auto_awesome_rounded,
        p.indigo,
        '无限次 AI 模拟卷与专项特训',
      ),
      (
        Icons.all_inclusive_rounded,
        p.green,
        '每日无限次全真模考与练习',
      ),
    ];

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.lg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'Premium 权益',
            style: IosText.headline(color: p.label),
          ),
          const SizedBox(height: IosSpacing.s12),
          for (var i = 0; i < items.length; i++) ...[
            Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Container(
                  width: 32,
                  height: 32,
                  alignment: Alignment.center,
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.xs,
                    color: items[i].$2.withValues(alpha: p.isDark ? 0.22 : 0.12),
                  ),
                  child: Icon(items[i].$1, size: 17, color: items[i].$2),
                ),
                const SizedBox(width: IosSpacing.s12),
                Expanded(
                  child: Text(
                    items[i].$3,
                    style: IosText.subheadline(color: p.label)
                        .copyWith(fontWeight: FontWeight.w600),
                  ),
                ),
              ],
            ),
            if (i < items.length - 1) ...[
              const SizedBox(height: IosSpacing.s12),
              Divider(height: 0.5, thickness: 0.5, color: p.separator),
              const SizedBox(height: IosSpacing.s12),
            ],
          ],
        ],
      ),
    );
  }

  Widget _buildContactList(BuildContext context, CelstPalette p) {
    return CelstGroupedList(
      header: '联系获取兑换码',
      children: [
        CelstGroupedRow(
          icon: Icons.email_rounded,
          iconBg: p.accent,
          title: '邮箱联系',
          subtitle: 'support@opencelst.cv',
          trailing: Icon(Icons.copy_rounded, size: 17, color: p.secondaryLabel),
          onTap: () => _copyContact(context, '邮箱', 'support@opencelst.cv'),
        ),
        CelstGroupedRow(
          icon: Icons.chat_rounded,
          iconBg: p.green,
          title: '开发者微信',
          subtitle: '13417147621 (Evander Y. Zhao)',
          trailing: Icon(Icons.copy_rounded, size: 17, color: p.secondaryLabel),
          onTap: () => _copyContact(context, '微信号', '13417147621'),
        ),
        CelstGroupedRow(
          icon: Icons.forum_rounded,
          iconBg: p.teal,
          title: '开发者微信',
          subtitle: '13417093336 (Kevin Lin)',
          trailing: Icon(Icons.copy_rounded, size: 17, color: p.secondaryLabel),
          onTap: () => _copyContact(context, '微信号', '13417093336'),
        ),
      ],
    );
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
          const AccountSubpageHeader(title: 'OpenCELST Premium'),
          Expanded(
            child: AnimatedBuilder(
              animation: authController,
              builder: (context, _) {
                final user = authController.user;
                final isPro = user?.isProActive == true;
                final isPermanent = user?.proPermanent == true;
                final expiresAt = user?.proExpiresAt;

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
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            if (isPro) ...[
                              GlassSurface(
                                material: GlassMaterial.regular,
                                shape: CelstShape.squircle(
                                  IosRadius.xl,
                                  side: BorderSide(
                                    color: p.greenBorder,
                                    width: 0.8,
                                  ),
                                ),
                                backdrop: false,
                                sheen: true,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 22,
                                  vertical: 20,
                                ),
                                child: Column(
                                  children: [
                                    Container(
                                      width: 56,
                                      height: 56,
                                      decoration: BoxDecoration(
                                        shape: BoxShape.circle,
                                        gradient: LinearGradient(
                                          begin: Alignment.topLeft,
                                          end: Alignment.bottomRight,
                                          colors: [p.green, p.teal],
                                        ),
                                        boxShadow: [
                                          BoxShadow(
                                            color: p.green.withValues(
                                              alpha: p.isDark ? 0.36 : 0.24,
                                            ),
                                            blurRadius: 16,
                                            offset: const Offset(0, 6),
                                          ),
                                        ],
                                      ),
                                      child: const Icon(
                                        Icons.check_rounded,
                                        size: 30,
                                        color: Colors.white,
                                      ),
                                    ),
                                    const SizedBox(height: 12),
                                    Text(
                                      '感谢支持 OpenCELST Premium',
                                      textAlign: TextAlign.center,
                                      style: IosText.title3(color: p.label),
                                    ),
                                    const SizedBox(height: 6),
                                    Text(
                                      '你的每一份支持，都在守护这方安静、纯粹的听说考场长久亮灯。愿你备考顺利，从容开口。',
                                      textAlign: TextAlign.center,
                                      style: IosText.footnote(
                                        color: p.secondaryLabel,
                                      ).copyWith(height: 1.55),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 14),
                              GlassSurface(
                                material: GlassMaterial.regular,
                                shape: CelstShape.squircle(
                                  IosRadius.xl,
                                  side: BorderSide(
                                    color: p.orangeBorder,
                                    width: 0.9,
                                  ),
                                ),
                                glow: p.orange.withValues(
                                  alpha: p.isDark ? 0.24 : 0.14,
                                ),
                                backdrop: false,
                                sheen: true,
                                padding: const EdgeInsets.all(22),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Container(
                                          width: 44,
                                          height: 44,
                                          alignment: Alignment.center,
                                          decoration:
                                              CelstShape.squircleDecoration(
                                            radius: IosRadius.sm,
                                            gradient: LinearGradient(
                                              begin: Alignment.topLeft,
                                              end: Alignment.bottomRight,
                                              colors: [p.orange, p.pink],
                                            ),
                                          ),
                                          child: const Icon(
                                            Icons.workspace_premium_rounded,
                                            size: 24,
                                            color: Colors.white,
                                          ),
                                        ),
                                        const SizedBox(width: IosSpacing.s12),
                                        Expanded(
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Text(
                                                'OpenCELST Premium',
                                                style:
                                                    IosText.title3(color: p.label)
                                                        .copyWith(
                                                  fontWeight: FontWeight.w700,
                                                ),
                                              ),
                                              const SizedBox(height: 2),
                                              Text(
                                                'Premium 权益生效中',
                                                style: IosText.caption1(
                                                  color: p.greenText,
                                                ).copyWith(
                                                  fontWeight: FontWeight.w600,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                        Container(
                                          padding: const EdgeInsets.symmetric(
                                            horizontal: 10,
                                            vertical: 4,
                                          ),
                                          decoration: BoxDecoration(
                                            color: p.greenBg,
                                            borderRadius: BorderRadius.circular(
                                              IosRadius.capsule,
                                            ),
                                            border: Border.all(
                                              color: p.greenBorder,
                                              width: 0.6,
                                            ),
                                          ),
                                          child: Transform.translate(
                                            offset: const Offset(0, -0.7),
                                            child: Text(
                                              'Premium',
                                              textHeightBehavior:
                                                  const TextHeightBehavior(
                                                applyHeightToFirstAscent: false,
                                                applyHeightToLastDescent: false,
                                                leadingDistribution:
                                                    TextLeadingDistribution.even,
                                              ),
                                              strutStyle: const StrutStyle(
                                                fontSize: 12,
                                                height: 1.0,
                                                forceStrutHeight: true,
                                              ),
                                              style: IosText.caption1(
                                                color: p.greenText,
                                              ).copyWith(
                                                fontWeight: FontWeight.w700,
                                                height: 1.0,
                                              ),
                                            ),
                                          ),
                                        ),
                                      ],
                                    ),
                                    const SizedBox(height: 18),
                                    Text(
                                      isPermanent || expiresAt == null
                                          ? '长期有效'
                                          : formatProRemaining(expiresAt),
                                      style: IosText.largeTitle(color: p.label)
                                          .copyWith(
                                        fontFeatures: IosText.tabular,
                                      ),
                                    ),
                                    const SizedBox(height: 4),
                                    Text(
                                      isPermanent || expiresAt == null
                                          ? '全部 48 套真题、AI 模拟卷与每日模考均已解锁。'
                                          : '有效期至 ${_formatDate(expiresAt)} · 全部权益已解锁',
                                      style: IosText.footnote(
                                        color: p.secondaryLabel,
                                      ).copyWith(
                                        fontFeatures: IosText.tabular,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 14),
                              _buildBenefitCard(p),
                              if (!isPermanent) ...[
                                const SizedBox(height: 14),
                                SizedBox(
                                  width: double.infinity,
                                  height: 48,
                                  child: GlassButton(
                                    variant: GlassButtonVariant.filled,
                                    onPressed: () => showProRedeemDialog(
                                      context,
                                      authController,
                                    ),
                                    child: const Text('使用兑换码续费 Premium'),
                                  ),
                                ),
                                const SizedBox(height: 16),
                                _buildContactList(context, p),
                              ],
                            ] else ...[
                              GlassSurface(
                                material: GlassMaterial.regular,
                                shape: CelstShape.squircle(
                                  IosRadius.xl,
                                  side: BorderSide(
                                    color: p.borderSubtle,
                                    width: 0.7,
                                  ),
                                ),
                                glow: p.accent.withValues(
                                  alpha: p.isDark ? 0.22 : 0.12,
                                ),
                                backdrop: false,
                                sheen: true,
                                padding: const EdgeInsets.all(22),
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Container(
                                          width: 44,
                                          height: 44,
                                          alignment: Alignment.center,
                                          decoration:
                                              CelstShape.squircleDecoration(
                                            radius: IosRadius.sm,
                                            gradient: LinearGradient(
                                              begin: Alignment.topLeft,
                                              end: Alignment.bottomRight,
                                              colors: [p.orange, p.pink],
                                            ),
                                          ),
                                          child: const Icon(
                                            Icons.workspace_premium_rounded,
                                            size: 24,
                                            color: Colors.white,
                                          ),
                                        ),
                                        const SizedBox(width: IosSpacing.s12),
                                        Expanded(
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Text(
                                                'OpenCELST Premium',
                                                style:
                                                    IosText.title3(color: p.label)
                                                        .copyWith(
                                                  fontWeight: FontWeight.w700,
                                                ),
                                              ),
                                              const SizedBox(height: 2),
                                              Text(
                                                user?.proStatus == 'expired'
                                                    ? '原权益已到期，欢迎继续同行'
                                                    : '有效期至 2027.3.31',
                                                style: IosText.caption1(
                                                  color: p.secondaryLabel,
                                                ).copyWith(
                                                  fontFeatures: IosText.tabular,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ),
                                        Row(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.baseline,
                                          textBaseline: TextBaseline.alphabetic,
                                          children: [
                                            Text(
                                              '¥',
                                              style: IosText.headline(
                                                color: p.accent,
                                              ),
                                            ),
                                            Text(
                                              '12',
                                              style: IosText.largeTitle(
                                                color: p.label,
                                              ).copyWith(
                                                fontFeatures: IosText.tabular,
                                              ),
                                            ),
                                          ],
                                        ),
                                      ],
                                    ),
                                    const SizedBox(height: 18),
                                    Text(
                                      '致每一位并肩前行的备考者',
                                      style: IosText.subheadline(color: p.label)
                                          .copyWith(
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                    const SizedBox(height: 8),
                                    Text(
                                      'OpenCELST 诞生于一个简单的念头：让每一位面对广东高考英语听说的同学，都能拥有一套顺手、安静、贴近考场的练习工具。这是一个非营利项目，由独立开发者利用业余时间持续打磨，不隶属于任何商业机构。',
                                      style: IosText.footnote(color: p.textBody)
                                          .copyWith(height: 1.65),
                                    ),
                                    const SizedBox(height: 10),
                                    Text(
                                      '但理想落地，总离不开真实的成本。云端服务器的持续运转、语音评测与大模型 API 的每一次调用、域名续费，以及日复一日的定期维护，都需要实打实的资金支撑。',
                                      style: IosText.footnote(color: p.textBody)
                                          .copyWith(height: 1.65),
                                    ),
                                    const SizedBox(height: 10),
                                    Text(
                                      '为了让这方小小的考场能够长久亮灯，我们向每一位希望开通 Premium 的同学收取 12 元，权益有效期一直延续至 2027 年 3 月 31 日。费用克制，去向坦诚；若你暂时只需使用免费额度，我们同样欢迎你安心练习。',
                                      style: IosText.footnote(color: p.textBody)
                                          .copyWith(height: 1.65),
                                    ),
                                    const SizedBox(height: 14),
                                    Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            'Evander Y. Zhao & Kevin Lin',
                                            style: IosText.caption1(
                                              color: p.secondaryLabel,
                                            ).copyWith(
                                              fontWeight: FontWeight.w600,
                                            ),
                                          ),
                                        ),
                                        Text(
                                          'OpenCELST 创始人',
                                          style: IosText.caption2(
                                            color: p.tertiaryLabel,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 14),
                              _buildBenefitCard(p),
                              const SizedBox(height: 14),
                              _buildContactList(context, p),
                              const SizedBox(height: 16),
                              SizedBox(
                                width: double.infinity,
                                height: 48,
                                child: GlassButton(
                                  variant: GlassButtonVariant.filled,
                                  onPressed: () => showProRedeemDialog(
                                    context,
                                    authController,
                                  ),
                                  child: const Text('输入兑换码开通 Premium'),
                                ),
                              ),
                            ],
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
