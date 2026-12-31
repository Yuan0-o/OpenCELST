import 'package:flutter/material.dart';

import '../../core/auth/auth_controller.dart';
import '../../core/auth/pro_plans_models.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

String _formatProDate(int ts) {
  final dt = DateTime.fromMillisecondsSinceEpoch(ts * 1000).toLocal();
  return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
}

/// Shows a modern iOS Liquid Glass thank-you modal with founder signature
/// immediately after a successful Pro code redemption.
Future<void> showProThankYouDialog(
  BuildContext context, {
  required int durationDays,
  int? proExpiresAt,
  bool stacked = false,
}) async {
  final expText =
      proExpiresAt != null ? '有效期至 ${_formatProDate(proExpiresAt)}' : '已生效';
  await showDialog<void>(
    context: context,
    barrierDismissible: true,
    builder: (ctx) {
      final p = CelstColors.of(ctx);
      return CelstAlertDialog(
        maxWidth: 380,
        material: GlassMaterial.modal,
        title: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 56,
              height: 56,
              alignment: Alignment.center,
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.md,
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [p.orange, p.pink],
                ),
                shadows: [
                  BoxShadow(
                    color: p.orange.withValues(alpha: p.isDark ? 0.38 : 0.28),
                    blurRadius: 18,
                    offset: const Offset(0, 6),
                  ),
                ],
              ),
              child: const Icon(
                Icons.favorite_rounded,
                size: 28,
                color: Colors.white,
              ),
            ),
            const SizedBox(height: IosSpacing.s12),
            Text(
              '感谢你的支持',
              style: IosText.title3(color: p.label).copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
              decoration: BoxDecoration(
                color: p.greenBg,
                borderRadius: BorderRadius.circular(IosRadius.capsule),
                border: Border.all(color: p.greenBorder, width: 0.6),
              ),
              child: Text(
                durationDays > 0
                    ? (stacked
                        ? 'Premium 已顺延叠加 $durationDays 天 · $expText'
                        : 'Premium 已增加 $durationDays 天 · $expText')
                    : 'Premium 权益 · $expText',
                style: IosText.caption2(color: p.greenText).copyWith(
                  fontWeight: FontWeight.w600,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '谢谢你愿意为 OpenCELST 添上一束光。每一份支持，都会落进服务器、语音评测与模型接口的日常运转里，让这方考场稳稳陪你走过备考的日夜。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.textBody).copyWith(height: 1.6),
            ),
            const SizedBox(height: 8),
            Text(
              '愿你在一次次跟读、问答与复述里积攒底气，走上考场时从容开口，不负热爱。',
              textAlign: TextAlign.center,
              style: IosText.footnote(color: p.textBody).copyWith(height: 1.6),
            ),
            const SizedBox(height: IosSpacing.s16),
            Container(
              padding: const EdgeInsets.symmetric(
                horizontal: IosSpacing.s16,
                vertical: IosSpacing.s12,
              ),
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.md,
                color: p.isDark
                    ? Colors.white.withValues(alpha: 0.06)
                    : Colors.white.withValues(alpha: 0.55),
                side: BorderSide(color: p.borderSubtle, width: 0.7),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    'Evander Y. Zhao & Kevin Lin',
                    textAlign: TextAlign.center,
                    style: IosText.subheadline(color: p.label).copyWith(
                      fontWeight: FontWeight.w700,
                      letterSpacing: 0.2,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    'OpenCELST 创始人',
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.secondaryLabel),
                  ),
                ],
              ),
            ),
          ],
        ),
        actions: [
          CelstAlertAction(
            label: const Text('开始练习'),
            isDefault: true,
            onPressed: () => Navigator.of(ctx).pop(),
          ),
        ],
      );
    },
  );
}

/// Modern iOS frosted-glass dialog for upgrading or renewing Pro via a one-time
/// redemption code. Returns `true` if redemption succeeded.
Future<bool> showProRedeemDialog(
  BuildContext context,
  AuthController authController, {
  String? reasonMessage,
  ProPlansConfig? proPlansConfig,
  ProPlanOption? selectedPlan,
}) async {
  final user = authController.user;
  final config = proPlansConfig ?? authController.proPlansConfig;
  final effectivePlan = config.isSelectionEnabled ? selectedPlan : null;
  final isRenew = user?.isProActive == true && user?.proPermanent != true;
  final hasBoundEmail = (user?.email ?? '').trim().isNotEmpty;
  final codeCtrl = TextEditingController();
  String? errorText;
  bool submitting = false;
  ({int durationDays, int? proExpiresAt, bool stacked})? redeemedInfo;

  try {
    final result = await showDialog<bool>(
      context: context,
      barrierDismissible: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            maxWidth: 390,
            material: GlassMaterial.modal,
            title: Row(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(
                  Icons.workspace_premium_rounded,
                  color: p.orange,
                  size: 22,
                ),
                const SizedBox(width: 6),
                Flexible(
                  child: Text(
                    isRenew ? '续费 OpenCELST Premium' : '开通 OpenCELST Premium',
                    maxLines: 2,
                    textAlign: TextAlign.center,
                    style: IosText.headline(color: p.label),
                  ),
                ),
              ],
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (reasonMessage != null &&
                    reasonMessage.trim().isNotEmpty) ...[
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: IosSpacing.s12,
                      vertical: 10,
                    ),
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      color: p.tertiaryFill,
                    ),
                    child: Text(
                      reasonMessage.trim(),
                      textAlign: TextAlign.center,
                      style: IosText.caption1(color: p.textBody)
                          .copyWith(height: 1.45),
                    ),
                  ),
                  const SizedBox(height: IosSpacing.s12),
                ],
                _ProBenefitRow(
                  icon: Icons.check_circle_rounded,
                  color: p.green,
                  text: '解锁全部 48 套历年真题与本地题包导入',
                ),
                const SizedBox(height: 6),
                _ProBenefitRow(
                  icon: Icons.check_circle_rounded,
                  color: p.green,
                  text: '无限次 AI 生成全新模拟卷与专项特训',
                ),
                const SizedBox(height: 6),
                _ProBenefitRow(
                  icon: Icons.check_circle_rounded,
                  color: p.green,
                  text: '每日模考不限次数（免费版每日 2 次）',
                ),
                const SizedBox(height: 6),
                _ProBenefitRow(
                  icon: Icons.check_circle_rounded,
                  color: p.green,
                  text: '除特殊说明外，多次兑换或邀请获赠的会员天数自动顺延叠加',
                ),
                const SizedBox(height: 12),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: IosSpacing.s12,
                    vertical: 9,
                  ),
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.sm,
                    color: p.orangeBg,
                    side: BorderSide(color: p.orangeBorder, width: 0.6),
                  ),
                  child: Text(
                    config.effectiveRedeemBannerText(
                      selectedPlan: effectivePlan,
                    ),
                    textAlign: TextAlign.center,
                    style: IosText.caption2(color: p.orangeText).copyWith(
                      height: 1.5,
                      fontFeatures: IosText.tabular,
                    ),
                  ),
                ),
                if (!hasBoundEmail) ...[
                  const SizedBox(height: 12),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: IosSpacing.s12,
                      vertical: 9,
                    ),
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      color: p.redBg,
                      side: BorderSide(color: p.redBorder, width: 0.6),
                    ),
                    child: Text(
                      '使用兑换码开通或续费 Premium 前，请先在「账号」中绑定邮箱',
                      textAlign: TextAlign.center,
                      style: IosText.caption1(color: p.redText).copyWith(
                        height: 1.45,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
                const SizedBox(height: 14),
                TextField(
                  controller: codeCtrl,
                  enabled: !submitting && hasBoundEmail,
                  textCapitalization: TextCapitalization.none,
                  autocorrect: false,
                  enableSuggestions: false,
                  style: IosText.subheadline(color: p.label).copyWith(
                    fontWeight: FontWeight.w600,
                    letterSpacing: 0.6,
                    fontFeatures: IosText.tabular,
                  ),
                  decoration: celstGlassInputDecoration(
                    p,
                    labelText: 'Premium 兑换码',
                    hintText: 'Premium-XXXX-XXXX-XXXX',
                  ),
                ),
                if (errorText != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    errorText!,
                    textAlign: TextAlign.center,
                    style: IosText.caption1(color: p.red),
                  ),
                ],
              ],
            ),
            actions: [
              CelstAlertAction(
                label: const Text('取消'),
                onPressed: submitting
                    ? null
                    : () => Navigator.of(ctx).pop(false),
              ),
              CelstAlertAction(
                label: Text(submitting ? '兑换中...' : '立即兑换'),
                isDefault: true,
                onPressed: (submitting || !hasBoundEmail)
                    ? null
                    : () async {
                        final rawCode = codeCtrl.text.trim();
                        if (rawCode.isEmpty) {
                          setLocal(() => errorText = '请输入 Premium 兑换码');
                          return;
                        }
                        setLocal(() {
                          submitting = true;
                          errorText = null;
                        });
                        try {
                          final res =
                              await authController.redeemProCode(rawCode);
                          redeemedInfo = (
                            durationDays: res.durationDays,
                            proExpiresAt: res.proExpiresAt,
                            stacked: res.stacked,
                          );
                          if (ctx.mounted) {
                            Navigator.of(ctx).pop(true);
                          }
                        } on AuthApiException catch (e) {
                          if (ctx.mounted) {
                            setLocal(() {
                              submitting = false;
                              errorText = e.message;
                            });
                          }
                        } catch (_) {
                          if (ctx.mounted) {
                            setLocal(() {
                              submitting = false;
                              errorText = '兑换失败，请稍后重试';
                            });
                          }
                        }
                      },
              ),
            ],
          );
        },
      ),
    );
    if (result == true && context.mounted && redeemedInfo != null) {
      await showProThankYouDialog(
        context,
        durationDays: redeemedInfo!.durationDays,
        proExpiresAt: redeemedInfo!.proExpiresAt,
        stacked: redeemedInfo!.stacked,
      );
    }
    return result == true;
  } finally {
    codeCtrl.dispose();
  }
}

class _ProBenefitRow extends StatelessWidget {
  final IconData icon;
  final Color color;
  final String text;

  const _ProBenefitRow({
    required this.icon,
    required this.color,
    required this.text,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 1),
          child: Icon(icon, size: 15, color: color),
        ),
        const SizedBox(width: IosSpacing.s8),
        Expanded(
          child: Text(
            text,
            style: IosText.caption1(color: p.label).copyWith(height: 1.35),
          ),
        ),
      ],
    );
  }
}
