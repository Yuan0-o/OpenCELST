import 'package:flutter/material.dart';

import '../../core/auth/auth_controller.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

String _formatProDate(int ts) {
  final dt = DateTime.fromMillisecondsSinceEpoch(ts * 1000).toLocal();
  return '${dt.year}-${dt.month.toString().padLeft(2, '0')}-${dt.day.toString().padLeft(2, '0')}';
}

/// Modern iOS frosted-glass dialog for upgrading or renewing Pro via a one-time
/// redemption code. Returns `true` if redemption succeeded.
Future<bool> showProRedeemDialog(
  BuildContext context,
  AuthController authController, {
  String? reasonMessage,
}) async {
  final user = authController.user;
  final isRenew = user?.isProActive == true && user?.proPermanent != true;
  final codeCtrl = TextEditingController();
  String? errorText;
  bool submitting = false;

  try {
    final result = await showDialog<bool>(
      context: context,
      barrierDismissible: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final p = CelstColors.of(ctx);
          return CelstAlertDialog(
            maxWidth: 380,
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
                Text(
                  isRenew ? '续费 Pro 会员' : '升级 Pro 会员',
                  style: IosText.headline(color: p.label),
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
                  text: '无限次 AI 生成全新模拟卷',
                ),
                const SizedBox(height: 6),
                _ProBenefitRow(
                  icon: Icons.check_circle_rounded,
                  color: p.green,
                  text: '每日模考不限次数（非 Pro 每日 2 次）',
                ),
                const SizedBox(height: 14),
                TextField(
                  controller: codeCtrl,
                  enabled: !submitting,
                  textCapitalization: TextCapitalization.characters,
                  autocorrect: false,
                  enableSuggestions: false,
                  style: IosText.subheadline(color: p.label).copyWith(
                    fontWeight: FontWeight.w600,
                    letterSpacing: 0.6,
                    fontFeatures: IosText.tabular,
                  ),
                  decoration: InputDecoration(
                    labelText: '一次性 Pro 兑换码',
                    hintText: 'PRO-XXXX-XXXX-XXXX',
                    filled: true,
                    fillColor: p.tertiaryFill,
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(IosRadius.sm),
                      borderSide: BorderSide(color: p.borderSubtle, width: 0.6),
                    ),
                    enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(IosRadius.sm),
                      borderSide: BorderSide(color: p.borderSubtle, width: 0.6),
                    ),
                    focusedBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(IosRadius.sm),
                      borderSide: BorderSide(color: p.accent, width: 1.2),
                    ),
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  '兑换码按时长累加有效期，一码仅限使用一次。',
                  textAlign: TextAlign.center,
                  style: IosText.caption2(color: p.secondaryLabel),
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
                onPressed: submitting
                    ? null
                    : () async {
                        final rawCode = codeCtrl.text.trim().toUpperCase();
                        if (rawCode.isEmpty) {
                          setLocal(() => errorText = '请输入 Pro 兑换码');
                          return;
                        }
                        setLocal(() {
                          submitting = true;
                          errorText = null;
                        });
                        try {
                          final res =
                              await authController.redeemProCode(rawCode);
                          if (ctx.mounted) {
                            Navigator.of(ctx).pop(true);
                          }
                          if (context.mounted) {
                            final expText = res.proExpiresAt != null
                                ? '，有效期至 ${_formatProDate(res.proExpiresAt!)}'
                                : '';
                            ScaffoldMessenger.of(context).showSnackBar(
                              SnackBar(
                                content: Text(
                                  '兑换成功！已增加 ${res.durationDays} 天 Pro 权益$expText',
                                ),
                              ),
                            );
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
