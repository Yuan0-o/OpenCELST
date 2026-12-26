import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../theme/theme_controller.dart';
import '../widgets/tab_hero_card.dart';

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
      subtitle: '功能开发中，敬请期待',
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
      subtitle: '功能开发中，敬请期待',
      headerExtra: _ThemePreferenceCard(),
    );
  }
}

class _ThemePreferenceCard extends StatelessWidget {
  const _ThemePreferenceCard();

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final controller = ThemeControllerScope.maybeOf(context);
    final current = controller?.mode ??
        (p.isDark ? ThemeMode.dark : ThemeMode.light);

    const options = [
      (ThemeMode.system, '跟随系统', Icons.brightness_auto_rounded),
      (ThemeMode.light, '浅色', Icons.light_mode_rounded),
      (ThemeMode.dark, '深色', Icons.dark_mode_rounded),
    ];

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(Icons.palette_outlined, size: 18, color: p.accent),
              const SizedBox(width: 8),
              Text(
                '外观主题',
                style: TextStyle(
                  fontSize: 14.5,
                  fontWeight: FontWeight.w700,
                  color: p.textPrimary,
                ),
              ),
              const Spacer(),
              Text(
                switch (current) {
                  ThemeMode.system => '跟随系统',
                  ThemeMode.light => '浅色模式',
                  ThemeMode.dark => '深色模式',
                },
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: p.textMuted,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.all(4),
            decoration: BoxDecoration(
              color: p.surfaceMuted,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: p.borderSubtle),
            ),
            child: Row(
              children: options.map((opt) {
                final active = current == opt.$1;
                return Expanded(
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: controller == null
                        ? null
                        : () => controller.setMode(opt.$1),
                    child: AnimatedContainer(
                      duration: const Duration(milliseconds: 200),
                      padding: const EdgeInsets.symmetric(vertical: 9),
                      decoration: BoxDecoration(
                        color: active ? p.surface : Colors.transparent,
                        borderRadius: BorderRadius.circular(8),
                        border: active
                            ? Border.all(color: p.accentBorder)
                            : Border.all(color: Colors.transparent),
                      ),
                      child: Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(
                            opt.$3,
                            size: 16,
                            color: active ? p.accentDark : p.textMuted,
                          ),
                          const SizedBox(width: 5),
                          Text(
                            opt.$2,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight:
                                  active ? FontWeight.w700 : FontWeight.w500,
                              color: active ? p.accentDark : p.textBody,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                );
              }).toList(),
            ),
          ),
        ],
      ),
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
  final Widget? headerExtra;
  final List<_PlaceholderFeature> features;

  const _PlaceholderTabBody({
    required this.icon,
    required this.title,
    required this.badge,
    required this.subtitle,
    this.headerExtra,
    this.features = const [],
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);

    return SingleChildScrollView(
      padding: celstTabScrollPadding(context),
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: celstTabMaxWidth(context)),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              CelstTabHeroCard(
                icon: icon,
                title: title,
                badge: badge,
                subtitle: subtitle,
              ),
              if (headerExtra != null) ...[
                SizedBox(height: desktop ? 16 : 14),
                headerExtra!,
              ],
              if (features.isNotEmpty) ...[
                SizedBox(height: desktop ? 16 : 14),
                Container(
                  padding: EdgeInsets.symmetric(
                    horizontal: desktop ? 22 : 16,
                    vertical: desktop ? 10 : 6,
                  ),
                  decoration: BoxDecoration(
                    color: p.surface,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: p.border),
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
                                    color: p.infoBg,
                                    borderRadius: BorderRadius.circular(9),
                                  ),
                                  child: Icon(
                                    feat.icon,
                                    size: 20,
                                    color: p.accentDark,
                                  ),
                                ),
                                const SizedBox(width: 12),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        feat.title,
                                        style: TextStyle(
                                          fontSize: 14.5,
                                          fontWeight: FontWeight.w700,
                                          color: p.textPrimary,
                                        ),
                                      ),
                                      const SizedBox(height: 3),
                                      Text(
                                        feat.description,
                                        style: TextStyle(
                                          fontSize: 12.5,
                                          height: 1.4,
                                          color: p.textMuted,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),
                          if (i < features.length - 1)
                            Divider(height: 1, color: p.divider),
                        ],
                      );
                    }),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
