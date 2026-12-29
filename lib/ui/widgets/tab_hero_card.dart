import 'package:flutter/material.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import 'floating_glass_nav_bar.dart';

/// Shared scroll padding for all four top-level tabs so the topmost large title
/// header starts at the exact same raised offset below the status bar on every platform.
EdgeInsets celstTabScrollPadding(BuildContext context) {
  final desktop = isDesktopLandscape(context);
  final safeTop = MediaQuery.paddingOf(context).top;
  return EdgeInsets.fromLTRB(
    desktop ? 24 : 16,
    safeTop + (desktop ? 35.2 : 28.8),
    desktop ? 24 : 16,
    floatingNavBottomClearance(context),
  );
}

/// Shared maximum content width for all four top-level tabs.
double celstTabMaxWidth(BuildContext context) {
  return isDesktopLandscape(context) ? kDesktopMaxWidth : 520.0;
}

enum _HeroBadgeMode { logo, icon, avatar }

/// Unified `68×68` iOS system rounded-square (squircle) leading badge used at the
/// exact same top-left position across all four top-level tabs.
///
/// Does not insert a [BackdropFilter] so scrolling stays smooth and the bottom
/// floating nav bar retains its single-[BackdropFilter] invariant.
class CelstTabHeroBadge extends StatelessWidget {
  final _HeroBadgeMode _mode;
  final Widget? _child;
  final IconData? _icon;
  final List<Color>? _gradientColors;
  final double _iconSize;
  final ImageProvider? _avatarImage;
  final String? _avatarInitial;
  final String? _avatarSeedKey;
  final VoidCallback? _onTap;
  final String _semanticLabel;

  const CelstTabHeroBadge.logo({
    super.key,
    required Widget child,
  })  : _mode = _HeroBadgeMode.logo,
        _child = child,
        _icon = null,
        _gradientColors = null,
        _iconSize = 36,
        _avatarImage = null,
        _avatarInitial = null,
        _avatarSeedKey = null,
        _onTap = null,
        _semanticLabel = 'OpenCELST Logo';

  const CelstTabHeroBadge.icon({
    super.key,
    required IconData icon,
    List<Color>? gradientColors,
    double iconSize = 36,
    String semanticLabel = '',
  })  : _mode = _HeroBadgeMode.icon,
        _child = null,
        _icon = icon,
        _gradientColors = gradientColors,
        _iconSize = iconSize,
        _avatarImage = null,
        _avatarInitial = null,
        _avatarSeedKey = null,
        _onTap = null,
        _semanticLabel = semanticLabel;

  const CelstTabHeroBadge.avatar({
    super.key,
    ImageProvider? image,
    String? initial,
    String? seedKey,
    VoidCallback? onTap,
    List<Color>? gradientColors,
    double iconSize = 36,
    String semanticLabel = '账号头像',
  })  : _mode = _HeroBadgeMode.avatar,
        _child = null,
        _icon = Icons.person_rounded,
        _gradientColors = gradientColors,
        _iconSize = iconSize,
        _avatarImage = image,
        _avatarInitial = initial,
        _avatarSeedKey = seedKey,
        _onTap = onTap,
        _semanticLabel = semanticLabel;

  Widget _buildInitialTile(CelstPalette p, String initial) {
    final seed = (_avatarSeedKey ?? initial).codeUnits.fold<int>(0, (a, b) => a + b);
    final palettePairs = <List<Color>>[
      [p.accent, p.indigo],
      [p.indigo, p.purple],
      [p.teal, p.accent],
      [p.green, p.teal],
      [p.orange, p.pink],
    ];
    final colors = _gradientColors ?? palettePairs[seed % palettePairs.length];
    final shape = CelstShape.squircle(CelstTabHeroCard.leadingRadius);
    return Container(
      width: CelstTabHeroCard.leadingSize,
      height: CelstTabHeroCard.leadingSize,
      decoration: CelstShape.squircleDecoration(
        radius: CelstTabHeroCard.leadingRadius,
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: colors,
        ),
        side: BorderSide(
          color: Colors.white.withValues(alpha: p.isDark ? 0.18 : 0.35),
          width: 0.6,
        ),
        shadows: [
          BoxShadow(
            color: colors.last.withValues(alpha: p.isDark ? 0.34 : 0.22),
            blurRadius: 14,
            offset: const Offset(0, 5),
          ),
        ],
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: Center(
          child: Text(
            initial,
            textAlign: TextAlign.center,
            textHeightBehavior: const TextHeightBehavior(
              applyHeightToFirstAscent: false,
              applyHeightToLastDescent: false,
              leadingDistribution: TextLeadingDistribution.even,
            ),
            strutStyle: const StrutStyle(
              fontSize: 30,
              height: 1.0,
              forceStrutHeight: true,
            ),
            style: IosText.title1(color: Colors.white).copyWith(
              fontWeight: FontWeight.w700,
              fontSize: 30,
              height: 1.0,
              letterSpacing: 0.0,
              leadingDistribution: TextLeadingDistribution.even,
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildIconTile(CelstPalette p, IconData iconData) {
    final provided = _gradientColors;
    final colors = (provided != null && provided.length >= 2)
        ? provided
        : <Color>[
            Color.lerp(p.accent, Colors.white, p.isDark ? 0.14 : 0.20) ??
                p.accent,
            p.accent,
          ];
    final shape = CelstShape.squircle(CelstTabHeroCard.leadingRadius);
    return Container(
      width: CelstTabHeroCard.leadingSize,
      height: CelstTabHeroCard.leadingSize,
      decoration: CelstShape.squircleDecoration(
        radius: CelstTabHeroCard.leadingRadius,
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: colors,
        ),
        side: BorderSide(
          color: Colors.white.withValues(alpha: p.isDark ? 0.18 : 0.35),
          width: 0.6,
        ),
        shadows: [
          BoxShadow(
            color: colors.last.withValues(alpha: p.isDark ? 0.34 : 0.22),
            blurRadius: 14,
            offset: const Offset(0, 5),
          ),
        ],
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: Stack(
          alignment: Alignment.center,
          children: [
            Positioned(
              top: 0,
              left: 0,
              right: 0,
              height: CelstTabHeroCard.leadingSize * 0.5,
              child: IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topCenter,
                      end: Alignment.bottomCenter,
                      colors: [
                        Colors.white.withValues(
                          alpha: p.isDark ? 0.14 : 0.24,
                        ),
                        Colors.white.withValues(alpha: 0.0),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            Icon(
              iconData,
              size: _iconSize,
              color: Colors.white,
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildLogoTile(CelstPalette p) {
    final isDark = p.isDark;
    final shape = CelstShape.squircle(CelstTabHeroCard.leadingRadius);
    return Container(
      width: CelstTabHeroCard.leadingSize,
      height: CelstTabHeroCard.leadingSize,
      decoration: CelstShape.squircleDecoration(
        radius: CelstTabHeroCard.leadingRadius,
        gradient: LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          stops: const [0.0, 0.52, 1.0],
          colors: isDark
              ? const [
                  IosColors.logoBadgeDarkStart,
                  IosColors.logoBadgeDarkMid,
                  IosColors.logoBadgeDarkEnd,
                ]
              : const [
                  IosColors.logoBadgeLightStart,
                  IosColors.logoBadgeLightMid,
                  IosColors.logoBadgeLightEnd,
                ],
        ),
        shadows: [
          BoxShadow(
            color: IosColors.logoBadgeShadowDeep
                .withValues(alpha: isDark ? 0.50 : 0.24),
            blurRadius: isDark ? 12 : 10,
            spreadRadius: -1,
            offset: const Offset(0, 4),
          ),
          BoxShadow(
            color: IosColors.logoBadgeGlowCyan
                .withValues(alpha: isDark ? 0.28 : 0.20),
            blurRadius: isDark ? 18 : 15,
            spreadRadius: -2,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      foregroundDecoration: CelstShape.squircleDecoration(
        radius: CelstTabHeroCard.leadingRadius,
        side: BorderSide(
          color: IosColors.logoBadgeGlowRim
              .withValues(alpha: isDark ? 0.44 : 0.36),
          width: isDark ? 0.9 : 0.75,
        ),
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: Stack(
          alignment: Alignment.center,
          fit: StackFit.expand,
          children: [
            // Inner bioluminescent backlight lifting the logo off the deep-sea base.
            Positioned.fill(
              child: IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: RadialGradient(
                      center: const Alignment(0.0, -0.06),
                      radius: 0.78,
                      stops: const [0.0, 0.52, 1.0],
                      colors: [
                        IosColors.logoBadgeGlowCyan
                            .withValues(alpha: isDark ? 0.24 : 0.28),
                        IosColors.logoBadgeGlowRim
                            .withValues(alpha: isDark ? 0.09 : 0.12),
                        IosColors.logoBadgeGlowCyan.withValues(alpha: 0.0),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            // Bottom-right pelagic refraction glow.
            Positioned.fill(
              child: IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: RadialGradient(
                      center: const Alignment(0.78, 0.86),
                      radius: 0.68,
                      colors: [
                        IosColors.logoBadgeGlowCyan
                            .withValues(alpha: isDark ? 0.20 : 0.16),
                        IosColors.logoBadgeGlowCyan.withValues(alpha: 0.0),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            // Top Liquid Glass specular sheen.
            Positioned(
              top: 0,
              left: 0,
              right: 0,
              height: CelstTabHeroCard.leadingSize * 0.52,
              child: IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomCenter,
                      stops: const [0.0, 0.45, 1.0],
                      colors: [
                        Colors.white.withValues(alpha: isDark ? 0.20 : 0.26),
                        IosColors.logoBadgeGlowRim
                            .withValues(alpha: isDark ? 0.06 : 0.08),
                        Colors.white.withValues(alpha: 0.0),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            // Top specular catchlight hairline.
            Positioned(
              top: 0.8,
              left: 12,
              right: 12,
              height: 1.0,
              child: IgnorePointer(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.centerLeft,
                      end: Alignment.centerRight,
                      colors: [
                        Colors.white.withValues(alpha: 0.0),
                        Colors.white.withValues(alpha: isDark ? 0.56 : 0.64),
                        Colors.white.withValues(alpha: 0.0),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(6),
              child: Center(child: _child),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    switch (_mode) {
      case _HeroBadgeMode.logo:
        return Semantics(
          label: _semanticLabel,
          image: true,
          child: _buildLogoTile(p),
        );

      case _HeroBadgeMode.icon:
        final tile = _buildIconTile(p, _icon ?? Icons.apps_rounded);
        if (_semanticLabel.isEmpty) return tile;
        return Semantics(
          label: _semanticLabel,
          child: tile,
        );

      case _HeroBadgeMode.avatar:
        final image = _avatarImage;
        final initial = _avatarInitial?.trim();
        final shape = CelstShape.squircle(CelstTabHeroCard.leadingRadius);
        final Widget fallbackTile = (initial != null && initial.isNotEmpty)
            ? _buildInitialTile(p, initial)
            : _buildIconTile(p, Icons.person_rounded);
        final tile = image != null
            ? Container(
                width: CelstTabHeroCard.leadingSize,
                height: CelstTabHeroCard.leadingSize,
                decoration: CelstShape.squircleDecoration(
                  radius: CelstTabHeroCard.leadingRadius,
                  color: p.secondaryGroupedBg,
                  side: BorderSide(color: p.borderSubtle, width: 0.6),
                  shadows: [
                    BoxShadow(
                      color: Colors.black.withValues(
                        alpha: p.isDark ? 0.36 : 0.08,
                      ),
                      blurRadius: 12,
                      offset: const Offset(0, 4),
                    ),
                  ],
                ),
                child: ClipPath(
                  clipper: ShapeBorderClipper(shape: shape),
                  child: Image(
                    image: image,
                    width: CelstTabHeroCard.leadingSize,
                    height: CelstTabHeroCard.leadingSize,
                    fit: BoxFit.cover,
                    errorBuilder: (_, __, ___) => fallbackTile,
                  ),
                ),
              )
            : fallbackTile;

        final onTap = _onTap;
        if (onTap == null) {
          return Semantics(
            label: _semanticLabel,
            image: image != null,
            child: tile,
          );
        }
        final showBadge = image != null || (initial != null && initial.isNotEmpty);
        final interactiveTile = showBadge
            ? Stack(
                clipBehavior: Clip.none,
                children: [
                  tile,
                  Positioned(
                    right: -2,
                    bottom: -2,
                    child: Container(
                      width: 22,
                      height: 22,
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        color: p.accent,
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: p.secondaryGroupedBg,
                          width: 2.0,
                        ),
                      ),
                      child: const Icon(
                        Icons.photo_camera_rounded,
                        size: 11,
                        color: Colors.white,
                      ),
                    ),
                  ),
                ],
              )
            : tile;
        return Semantics(
          button: true,
          label: _semanticLabel,
          child: PressableScale(
            child: MouseRegion(
              cursor: SystemMouseCursors.click,
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: onTap,
                child: interactiveTile,
              ),
            ),
          ),
        );
    }
  }
}

/// Modern iOS Large Title header rendered directly over the ambient background
/// across all four top-level tabs (`首页`, `板块特训`, `历史成绩`, `账号`).
///
/// Preserves the `CelstTabHeroCard` class name and identical outer geometry across
/// all four tabs while anchoring a shared `68×68` squircle badge on the top left.
class CelstTabHeroCard extends StatelessWidget {
  static const Key leadingKey = Key('tab-hero-leading');
  static const double leadingSize = 68.0;
  static const double leadingRadius = IosRadius.md;

  final IconData? icon;
  final List<Color>? iconGradient;
  final Widget? leading;
  final String title;
  final String? badge;
  final String subtitle;
  final Widget? trailing;
  final VoidCallback? onTitleTap;
  final bool showTitleEditIcon;

  const CelstTabHeroCard({
    super.key,
    this.icon,
    this.iconGradient,
    this.leading,
    required this.title,
    this.badge,
    required this.subtitle,
    this.trailing,
    this.onTitleTap,
    this.showTitleEditIcon = false,
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);
    final badgeText = badge;
    final titleStyle = desktop
        ? IosText.largeTitle(color: p.label)
        : IosText.title1(color: p.label).copyWith(fontSize: 30, height: 36 / 30);
    final Widget? resolvedLeading = leading ??
        (icon != null
            ? CelstTabHeroBadge.icon(
                icon: icon!,
                gradientColors: iconGradient,
              )
            : null);

    return Padding(
      padding: desktop
          ? const EdgeInsets.symmetric(horizontal: 4, vertical: 8)
          : const EdgeInsets.symmetric(horizontal: 2, vertical: 6),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: leadingSize),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (resolvedLeading != null) ...[
              SizedBox(
                key: leadingKey,
                width: leadingSize,
                height: leadingSize,
                child: resolvedLeading,
              ),
              SizedBox(width: desktop ? IosSpacing.s16 : IosSpacing.s12),
            ],
            Expanded(
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: leadingSize),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisAlignment: MainAxisAlignment.center,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.center,
                      children: [
                        Flexible(
                          child: onTitleTap == null
                              ? Text(
                                  title,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: titleStyle,
                                )
                              : MouseRegion(
                                  cursor: SystemMouseCursors.click,
                                  child: GestureDetector(
                                    behavior: HitTestBehavior.opaque,
                                    onTap: onTitleTap,
                                    child: Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Flexible(
                                          child: Text(
                                            title,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: titleStyle,
                                          ),
                                        ),
                                        if (showTitleEditIcon) ...[
                                          const SizedBox(width: 6),
                                          Icon(
                                            Icons.edit_rounded,
                                            size: 16,
                                            color: p.secondaryLabel,
                                          ),
                                        ],
                                      ],
                                    ),
                                  ),
                                ),
                        ),
                        if (badgeText != null && badgeText.isNotEmpty) ...[
                          const SizedBox(width: 6),
                          CelstPillBadge(
                            label: badgeText,
                            color: p.accentDark,
                            backgroundColor: p.accentSoft,
                            borderColor: p.accentBorder,
                            borderWidth: 0.6,
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            tabular: false,
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: (desktop
                              ? IosText.subheadline(color: p.secondaryLabel)
                              : IosText.footnote(color: p.secondaryLabel))
                          .copyWith(height: 1.35),
                    ),
                  ],
                ),
              ),
            ),
            if (trailing != null) ...[
              const SizedBox(width: IosSpacing.s16),
              SizedBox(
                height: leadingSize,
                child: Center(child: trailing!),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
