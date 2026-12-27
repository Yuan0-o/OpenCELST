import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/tab_hero_card.dart';
import 'account_tab_view.dart';

class SectionTrainingPlaceholderView extends StatelessWidget {
  final ScrollController? scrollController;

  const SectionTrainingPlaceholderView({super.key, this.scrollController});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return _PlaceholderTabBody(
      scrollController: scrollController,
      leading: CelstTabHeroBadge.icon(
        icon: Icons.layers_rounded,
        gradientColors: [p.indigo, p.accent],
      ),
      title: '板块特训',
      subtitle: '按题型拆分专项突破，针对薄弱环节高效提分',
      features: const [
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
  final ScrollController? scrollController;

  const HistoryScoresPlaceholderView({super.key, this.scrollController});

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return _PlaceholderTabBody(
      scrollController: scrollController,
      leading: CelstTabHeroBadge.icon(
        icon: Icons.bar_chart_rounded,
        gradientColors: [p.teal, p.green],
      ),
      title: '历史成绩',
      subtitle: '功能开发中，敬请期待',
    );
  }
}

class AccountPlaceholderView extends StatelessWidget {
  final ScrollController? scrollController;
  final ImageProvider? avatarImage;
  final VoidCallback? onAvatarTap;

  const AccountPlaceholderView({
    super.key,
    this.scrollController,
    this.avatarImage,
    this.onAvatarTap,
  });

  @override
  Widget build(BuildContext context) {
    return _PlaceholderTabBody(
      scrollController: scrollController,
      leading: CelstTabHeroBadge.avatar(
        image: avatarImage,
        onTap: onAvatarTap,
      ),
      title: '账号',
      subtitle: '功能开发中，敬请期待',
      trailing: const AccountThemeToggleButton(
        buttonKey: AccountTabView.themeToggleKey,
      ),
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
  final ScrollController? scrollController;
  final Widget? leading;
  final String title;
  final String subtitle;
  final Widget? trailing;
  final List<_PlaceholderFeature> features;

  const _PlaceholderTabBody({
    this.scrollController,
    this.leading,
    required this.title,
    required this.subtitle,
    this.trailing,
    this.features = const [],
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);

    return ScrollConfiguration(
      behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
      child: SingleChildScrollView(
      physics: const NeverScrollableScrollPhysics(),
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
                leading: leading,
                title: title,
                subtitle: subtitle,
                trailing: trailing,
              ),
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
      ),
    );
  }
}
