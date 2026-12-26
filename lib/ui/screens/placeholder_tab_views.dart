import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../widgets/floating_glass_nav_bar.dart';

class SectionTrainingPlaceholderView extends StatelessWidget {
  const SectionTrainingPlaceholderView({super.key});

  @override
  Widget build(BuildContext context) {
    return const _PlaceholderTabBody(
      icon: Icons.layers_rounded,
      title: '板块特训',
      badge: '即将上线',
      subtitle: '按题型拆分专项突破，针对薄弱环节高效提分',
      features: [
        _PlaceholderFeature(
          icon: Icons.record_voice_over_rounded,
          title: 'Part A · 模仿朗读特训',
          description: '逐句跟读、音素纠音与语速节奏训练',
        ),
        _PlaceholderFeature(
          icon: Icons.forum_rounded,
          title: 'Part B · 角色扮演特训',
          description: '三问句型专项与五答快速反应训练',
        ),
        _PlaceholderFeature(
          icon: Icons.auto_stories_rounded,
          title: 'Part C · 故事复述特训',
          description: '要点抓取、笔记速记与连贯复述训练',
        ),
      ],
    );
  }
}

class HistoryScoresPlaceholderView extends StatelessWidget {
  const HistoryScoresPlaceholderView({super.key});

  @override
  Widget build(BuildContext context) {
    return const _PlaceholderTabBody(
      icon: Icons.bar_chart_rounded,
      title: '历史成绩',
      badge: '即将上线',
      subtitle: '完整记录历次模考成绩与发音成长曲线',
      features: [
        _PlaceholderFeature(
          icon: Icons.history_edu_rounded,
          title: '模考成绩档案',
          description: '按时间与试卷回看卷面分与高考折算分',
        ),
        _PlaceholderFeature(
          icon: Icons.show_chart_rounded,
          title: '分项能力趋势',
          description: '追踪 Part A / B / C 得分变化与薄弱点',
        ),
        _PlaceholderFeature(
          icon: Icons.graphic_eq_rounded,
          title: '录音与诊断回放',
          description: '随时复听历史作答录音与逐词纠音报告',
        ),
      ],
    );
  }
}

class AccountPlaceholderView extends StatelessWidget {
  const AccountPlaceholderView({super.key});

  @override
  Widget build(BuildContext context) {
    return const _PlaceholderTabBody(
      icon: Icons.person_rounded,
      title: '账号',
      badge: '即将上线',
      subtitle: '登录同步学习进度、历史成绩与跨设备偏好设置',
      features: [
        _PlaceholderFeature(
          icon: Icons.cloud_sync_rounded,
          title: '云端数据同步',
          description: '手机、平板与电脑端自动同步模考记录',
        ),
        _PlaceholderFeature(
          icon: Icons.tune_rounded,
          title: '个性化学习偏好',
          description: '保存放音/录音音量、目标分数与训练计划',
        ),
        _PlaceholderFeature(
          icon: Icons.info_outline_rounded,
          title: '关于 OpenCELST',
          description: '开源广东高考英语听说模拟训练系统',
        ),
      ],
    );
  }
}

class _PlaceholderFeature {
  final IconData icon;
  final String title;
  final String description;

  const _PlaceholderFeature({
    required this.icon,
    required this.title,
    required this.description,
  });
}

class _PlaceholderTabBody extends StatelessWidget {
  final IconData icon;
  final String title;
  final String badge;
  final String subtitle;
  final List<_PlaceholderFeature> features;

  const _PlaceholderTabBody({
    required this.icon,
    required this.title,
    required this.badge,
    required this.subtitle,
    required this.features,
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);

    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        desktop ? 24 : 16,
        desktop ? 24 : 16,
        desktop ? 24 : 16,
        floatingNavBottomClearance(context),
      ),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: desktop ? 760 : 520),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: CelstColors.cardBorder),
                ),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(11),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Container(height: 4, color: CelstColors.bluePrimary),
                      Padding(
                        padding: EdgeInsets.all(desktop ? 28 : 20),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.center,
                          children: [
                            Container(
                              width: desktop ? 56 : 48,
                              height: desktop ? 56 : 48,
                              decoration: const BoxDecoration(
                                color: CelstColors.infoBg,
                                shape: BoxShape.circle,
                              ),
                              child: Icon(
                                icon,
                                size: desktop ? 28 : 24,
                                color: CelstColors.bluePrimary,
                              ),
                            ),
                            SizedBox(width: desktop ? 18 : 14),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Wrap(
                                    spacing: 8,
                                    runSpacing: 6,
                                    crossAxisAlignment: WrapCrossAlignment.center,
                                    children: [
                                      Text(
                                        title,
                                        style: TextStyle(
                                          fontSize: desktop ? 22 : 18.5,
                                          fontWeight: FontWeight.w800,
                                          color: CelstColors.textPrimary,
                                        ),
                                      ),
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 8,
                                          vertical: 3,
                                        ),
                                        decoration: BoxDecoration(
                                          color: CelstColors.infoBg,
                                          borderRadius: BorderRadius.circular(999),
                                          border: Border.all(color: CelstColors.infoBorder),
                                        ),
                                        child: Text(
                                          badge,
                                          style: const TextStyle(
                                            fontSize: 11,
                                            fontWeight: FontWeight.w700,
                                            color: CelstColors.blueDark,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 6),
                                  Text(
                                    subtitle,
                                    style: TextStyle(
                                      fontSize: desktop ? 14 : 13,
                                      height: 1.45,
                                      color: CelstColors.textMuted,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 14),
              Container(
                padding: EdgeInsets.symmetric(
                  horizontal: desktop ? 22 : 16,
                  vertical: desktop ? 10 : 6,
                ),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: CelstColors.cardBorder),
                ),
                child: Column(
                  children: List.generate(features.length, (i) {
                    final feat = features[i];
                    return Column(
                      children: [
                        Padding(
                          padding: EdgeInsets.symmetric(vertical: desktop ? 14 : 12),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Container(
                                width: 38,
                                height: 38,
                                decoration: BoxDecoration(
                                  color: CelstColors.infoBg,
                                  borderRadius: BorderRadius.circular(9),
                                ),
                                child: Icon(
                                  feat.icon,
                                  size: 20,
                                  color: CelstColors.blueDark,
                                ),
                              ),
                              const SizedBox(width: 12),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      feat.title,
                                      style: const TextStyle(
                                        fontSize: 14.5,
                                        fontWeight: FontWeight.w700,
                                        color: CelstColors.textPrimary,
                                      ),
                                    ),
                                    const SizedBox(height: 3),
                                    Text(
                                      feat.description,
                                      style: const TextStyle(
                                        fontSize: 12.5,
                                        height: 1.4,
                                        color: CelstColors.textMuted,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                        if (i < features.length - 1)
                          const Divider(height: 1, color: Color(0xFFEEF2F7)),
                      ],
                    );
                  }),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
