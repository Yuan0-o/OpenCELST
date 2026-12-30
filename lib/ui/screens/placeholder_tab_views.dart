import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import '../widgets/tab_hero_card.dart';
import 'account_tab_view.dart';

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
                  leading: CelstTabHeroBadge.avatar(
                    image: avatarImage,
                    onTap: onAvatarTap,
                  ),
                  title: '账号',
                  subtitle: '功能开发中，敬请期待',
                  trailing: const AccountThemeToggleButton(
                    buttonKey: AccountTabView.themeToggleKey,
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
