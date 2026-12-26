import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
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
          tone: _FeatureTone.accent,
        ),
        _PlaceholderFeature(
          icon: Icons.forum_rounded,
          title: 'Part B · 角色扮演特训',
          description: '三问句型专项与五答快速反应训练',
          tone: _FeatureTone.indigo,
        ),
        _PlaceholderFeature(
          icon: Icons.auto_stories_rounded,
          title: 'Part C · 故事复述特训',
          description: '要点抓取、笔记速记与连贯复述训练',
          tone: _FeatureTone.teal,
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
      headerExtra: _AppearanceSettingsSection(),
    );
  }
}

class _AppearanceSettingsSection extends StatelessWidget {
  const _AppearanceSettingsSection();

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final controller = ThemeControllerScope.maybeOf(context);
    final current = controller?.mode ??
        (p.isDark ? ThemeMode.dark : ThemeMode.light);
    final reduceTransparency = controller?.reduceTransparency ?? false;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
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
                    switch (current) {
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
                value: current,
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
        const SizedBox(height: IosSpacing.s12),
        CelstGroupedList(
          children: [
            CelstGroupedRow(
              icon: Icons.blur_off_rounded,
              iconBg: p.teal,
              title: '减少透明度',
              subtitle: '降低磨砂玻璃模糊效果以提升可读性与性能',
              trailing: Switch.adaptive(
                value: reduceTransparency,
                activeTrackColor: p.green,
                onChanged: controller == null
                    ? null
                    : (v) {
                        triggerIosHaptic(selection: true);
                        controller.setReduceTransparency(v);
                      },
              ),
            ),
          ],
        ),
      ],
    );
  }
}

enum _FeatureTone { accent, indigo, teal }

class _PlaceholderFeature {
  final IconData icon;
  final String title;
  final String description;
  final _FeatureTone tone;

  const _PlaceholderFeature({
    required this.icon,
    required this.title,
    required this.description,
    this.tone = _FeatureTone.accent,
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
                CelstGroupedList(
                  children: features.map((feat) {
                    final color = switch (feat.tone) {
                      _FeatureTone.accent => p.accent,
                      _FeatureTone.indigo => p.indigo,
                      _FeatureTone.teal => p.teal,
                    };
                    return CelstGroupedRow(
                      icon: feat.icon,
                      iconBg: color,
                      title: feat.title,
                      subtitle: feat.description,
                      showChevron: true,
                    );
                  }).toList(),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
