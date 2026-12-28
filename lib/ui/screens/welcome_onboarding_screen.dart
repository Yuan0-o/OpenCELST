import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// Post-registration welcome onboarding screen featuring four core sections:
/// 品牌初心, 开源条款, 隐私政策, and 风险提示.
class WelcomeOnboardingScreen extends StatelessWidget {
  final String username;
  final VoidCallback onContinue;

  const WelcomeOnboardingScreen({
    super.key,
    required this.username,
    required this.onContinue,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final displayName = username.trim().isNotEmpty ? username.trim() : '同学';

    final cards = <({
      IconData icon,
      List<Color> colors,
      String title,
      String body,
    })>[
      (
        icon: Icons.favorite_rounded,
        colors: [p.accent, p.indigo],
        title: '品牌初心',
        body: '听说考试拼的是每一次真实开口。我们把广东高考英语听说的全真流程做成开源、安静、跨平台的工具，'
            '希望好的练习体验不必受限于设备与门槛，能稳稳陪你走过备考的每一天。',
      ),
      (
        icon: Icons.code_rounded,
        colors: [p.teal, p.accent],
        title: '开源条款',
        body: 'OpenCELST 基于 MIT License 开源，代码透明接受检验。本项目为非营利性、非公益性独立项目，'
            '与任何商业软件或官方考试机构均无隶属关系；你可以在遵守许可声明的前提下自由学习、修改与分享。',
      ),
      (
        icon: Icons.privacy_tip_rounded,
        colors: [p.green, p.teal],
        title: '隐私政策',
        body: '考试与练习录音仅在内存与评分通道中临时流转，不用于训练模型，也不会出售给任何第三方。'
            '你的账号资料、邮箱与历史成绩严格按用户隔离保存，你随时可以导出工单、管理邮箱或永久注销账号。',
      ),
      (
        icon: Icons.shield_outlined,
        colors: [p.orange, p.pink],
        title: '风险提示',
        body: '模拟评分与 AI 出题结果仅供日常学习诊断参考，不代表正式高考成绩。请妥善保管账号密码，'
            '强烈建议绑定邮箱以便找回账号；使用自备或导入的试卷素材时，请确保来源合法合规。',
      ),
    ];

    return Scaffold(
      backgroundColor: Colors.transparent,
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 720),
            child: Column(
              children: [
                Expanded(
                  child: SingleChildScrollView(
                    physics: const BouncingScrollPhysics(),
                    padding: const EdgeInsets.fromLTRB(20, 24, 20, 20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Center(
                          child: Container(
                            width: 64,
                            height: 64,
                            decoration: CelstShape.squircleDecoration(
                              radius: IosRadius.lg,
                              gradient: LinearGradient(
                                begin: Alignment.topLeft,
                                end: Alignment.bottomRight,
                                colors: [p.accent, p.indigo],
                              ),
                              shadows: [
                                BoxShadow(
                                  color: p.accent.withValues(
                                    alpha: p.isDark ? 0.36 : 0.24,
                                  ),
                                  blurRadius: 18,
                                  offset: const Offset(0, 8),
                                ),
                              ],
                            ),
                            child: const Icon(
                              Icons.waving_hand_rounded,
                              size: 30,
                              color: Colors.white,
                            ),
                          ),
                        ),
                        const SizedBox(height: 16),
                        Text(
                          '欢迎加入 OpenCELST，$displayName',
                          textAlign: TextAlign.center,
                          style: IosText.title1(color: p.label),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          '开始练习前，请花一分钟了解以下四项说明',
                          textAlign: TextAlign.center,
                          style: IosText.subheadline(color: p.secondaryLabel),
                        ),
                        const SizedBox(height: 22),
                        for (var i = 0; i < cards.length; i++) ...[
                          GlassSurface(
                            backdrop: false,
                            shape: CelstShape.squircle(IosRadius.lg),
                            padding: const EdgeInsets.all(18),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Container(
                                  width: 40,
                                  height: 40,
                                  decoration: CelstShape.squircleDecoration(
                                    radius: IosRadius.sm,
                                    gradient: LinearGradient(
                                      begin: Alignment.topLeft,
                                      end: Alignment.bottomRight,
                                      colors: cards[i].colors,
                                    ),
                                  ),
                                  child: Icon(
                                    cards[i].icon,
                                    size: 20,
                                    color: Colors.white,
                                  ),
                                ),
                                const SizedBox(width: 14),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        cards[i].title,
                                        style: IosText.headline(color: p.label),
                                      ),
                                      const SizedBox(height: 6),
                                      Text(
                                        cards[i].body,
                                        style: IosText.subheadline(
                                          color: p.secondaryLabel,
                                        ).copyWith(height: 1.5),
                                      ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),
                          if (i < cards.length - 1) const SizedBox(height: 12),
                        ],
                      ],
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 20),
                  child: SizedBox(
                    width: double.infinity,
                    height: 50,
                    child: GlassButton(
                      variant: GlassButtonVariant.filled,
                      onPressed: onContinue,
                      child: const Text('已知晓，开始使用'),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
