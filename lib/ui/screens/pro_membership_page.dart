import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
import '../../core/auth/pro_plans_models.dart';
import '../../core/update/external_url_opener.dart';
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

String _formatLitSinceLabel(int? createdAt) {
  if (createdAt == null || createdAt <= 0) return '点灯同行';
  final dt = DateTime.fromMillisecondsSinceEpoch(createdAt * 1000).toLocal();
  return '点灯于 ${dt.year}.${dt.month.toString().padLeft(2, '0')}';
}

String _formatGuardianLabel(String? userId) {
  final digits = (userId ?? '').trim().replaceAll(RegExp(r'\D'), '');
  if (digits.isEmpty) return '守护者 #0001';
  final tail = digits.length > 4
      ? digits.substring(digits.length - 4)
      : digits.padLeft(4, '0');
  return '守护者 #$tail';
}

bool _isFlutterTestBinding() {
  try {
    return WidgetsBinding.instance.runtimeType
        .toString()
        .contains('TestWidgetsFlutterBinding');
  } catch (_) {
    return false;
  }
}

/// Shared frosted-glass navigation header for Account secondary pages.
///
/// When [transparent] is `true`, renders seamlessly over immersive pages
/// without a chrome backdrop slab.
class AccountSubpageHeader extends StatelessWidget {
  final String title;
  final Widget? trailing;
  final bool transparent;
  final Color? backIconColor;
  final Color? titleColor;

  const AccountSubpageHeader({
    super.key,
    required this.title,
    this.trailing,
    this.transparent = false,
    this.backIconColor,
    this.titleColor,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final safeTop = MediaQuery.paddingOf(context).top;
    final padding = EdgeInsets.fromLTRB(8, safeTop + 6, 12, 8);
    final content = SizedBox(
      height: IosSpacing.s44,
      child: Row(
        children: [
          SizedBox(
            width: IosSpacing.s44,
            height: IosSpacing.s44,
            child: IconButton(
              tooltip: '返回',
              hoverColor: Colors.transparent,
              focusColor: Colors.transparent,
              highlightColor: Colors.transparent,
              splashColor: Colors.transparent,
              onPressed: () {
                final route = ModalRoute.of(context);
                if (route != null && !route.isCurrent) return;
                Navigator.of(context).maybePop();
              },
              icon: Icon(
                Icons.arrow_back_ios_new_rounded,
                size: 19,
                color: backIconColor ?? p.accent,
              ),
            ),
          ),
          Expanded(
            child: Text(
              title,
              textAlign: TextAlign.center,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: IosText.headline(color: titleColor ?? p.label),
            ),
          ),
          SizedBox(
            width: IosSpacing.s44,
            height: IosSpacing.s44,
            child: trailing ?? const SizedBox.shrink(),
          ),
        ],
      ),
    );

    if (transparent) {
      return Padding(
        padding: padding,
        child: content,
      );
    }

    return GlassSurface(
      material: GlassMaterial.chrome,
      shape: const RoundedRectangleBorder(),
      elevated: false,
      padding: padding,
      child: content,
    );
  }
}

/// Soft top-center radial warm-gold ambient halo evoking a quietly lit exam room,
/// plus subtle deterministic micro-grain to eliminate dark-mode gradient banding.
class _PremiumAmbientGlowPainter extends CustomPainter {
  final bool isDark;

  const _PremiumAmbientGlowPainter({required this.isDark});

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width * 0.5, -size.height * 0.04);
    final radius = math.max(
      math.max(size.width * 0.95, size.height * 0.55),
      360.0,
    );
    final rect = Rect.fromCircle(center: center, radius: radius);

    final glowPaint = Paint()
      ..shader = RadialGradient(
        center: Alignment.center,
        radius: 1.0,
        colors: [
          IosColors.premiumGold.withValues(alpha: isDark ? 0.11 : 0.16),
          IosColors.premiumGold.withValues(alpha: isDark ? 0.045 : 0.07),
          Colors.transparent,
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(rect);
    canvas.drawRect(Offset.zero & size, glowPaint);

    final dotPaint = Paint()
      ..color = (isDark ? Colors.white : IosColors.premiumGoldOnLight)
          .withValues(alpha: isDark ? 0.015 : 0.010);
    final step = math.max(18.0, size.longestSide / 64.0);
    var seed = 29307;
    for (var y = 0.0; y < size.height; y += step) {
      for (var x = 0.0; x < size.width; x += step) {
        seed = (seed * 1664525 + 1013904223) & 0x7fffffff;
        final ox = ((seed % 100) / 100.0) * step;
        final oy = (((seed >> 7) % 100) / 100.0) * step;
        canvas.drawRect(Rect.fromLTWH(x + ox, y + oy, 1.1, 1.1), dotPaint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _PremiumAmbientGlowPainter oldDelegate) {
    return oldDelegate.isDark != isDark;
  }
}

/// Brushed metallic card base + subtle diagonal champagne-gold sheen + fine grain.
class _PhysicalCardSurfacePainter extends CustomPainter {
  final bool isDark;

  const _PhysicalCardSurfacePainter({required this.isDark});

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;

    final basePaint = Paint()
      ..shader = LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: isDark
            ? const [
                IosColors.premiumCardSurfaceDarkTop,
                IosColors.premiumCardSurfaceDark,
                IosColors.premiumCardSurfaceDarkBottom,
              ]
            : const [
                IosColors.premiumCardSurfaceLightTop,
                IosColors.premiumCardSurfaceLight,
                IosColors.premiumCardSurfaceLightBottom,
              ],
        stops: const [0.0, 0.52, 1.0],
      ).createShader(bounds);
    canvas.drawRect(bounds, basePaint);

    // Restrained ~35° diagonal specular highlight sweeping across the card face.
    final sheenPaint = Paint()
      ..shader = LinearGradient(
        begin: const Alignment(-0.9, -1.0),
        end: const Alignment(0.9, 1.0),
        colors: [
          Colors.transparent,
          IosColors.premiumGoldLight.withValues(alpha: isDark ? 0.055 : 0.10),
          Colors.transparent,
        ],
        stops: const [0.18, 0.46, 0.78],
      ).createShader(bounds);
    canvas.drawRect(bounds, sheenPaint);

    // Subtle top-left corner radial warmth.
    final cornerGlow = Paint()
      ..shader = RadialGradient(
        center: const Alignment(-0.85, -0.95),
        radius: 1.15,
        colors: [
          IosColors.premiumGold.withValues(alpha: isDark ? 0.07 : 0.09),
          Colors.transparent,
        ],
      ).createShader(bounds);
    canvas.drawRect(bounds, cornerGlow);

    // Fine anodized micro-grain texture.
    final grainPaint = Paint()
      ..color = (isDark ? Colors.white : IosColors.premiumGoldOnLight)
          .withValues(alpha: isDark ? 0.022 : 0.014);
    const step = 9.0;
    var seed = 4129;
    for (var y = 0.0; y < size.height; y += step) {
      for (var x = 0.0; x < size.width; x += step) {
        seed = (seed * 1664525 + 1013904223) & 0x7fffffff;
        final ox = ((seed % 100) / 100.0) * step;
        final oy = (((seed >> 7) % 100) / 100.0) * step;
        canvas.drawRect(Rect.fromLTWH(x + ox, y + oy, 1.0, 1.0), grainPaint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _PhysicalCardSurfacePainter oldDelegate) {
    return oldDelegate.isDark != isDark;
  }
}

/// Top-left bright, bottom-right dim gradient hairline border for the physical card.
class _PhysicalCardRimPainter extends CustomPainter {
  final bool isDark;

  const _PhysicalCardRimPainter({
    required this.isDark,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 1 || size.height <= 1) return;
    final rect = (Offset.zero & size).deflate(0.5);
    final path = CelstShape.squircle(IosRadius.lg).getOuterPath(rect);
    final rimPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0
      ..shader = LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: isDark
            ? [
                IosColors.premiumGoldBorderTop,
                IosColors.premiumGold.withValues(alpha: 0.12),
                IosColors.premiumHairlineDark,
              ]
            : [
                IosColors.premiumGoldOnLight.withValues(alpha: 0.42),
                IosColors.premiumGold.withValues(alpha: 0.24),
                IosColors.premiumHairlineLight,
              ],
        stops: const [0.0, 0.45, 1.0],
      ).createShader(rect);
    canvas.drawPath(path, rimPaint);
  }

  @override
  bool shouldRepaint(covariant _PhysicalCardRimPainter oldDelegate) {
    return oldDelegate.isDark != isDark;
  }
}

/// Subtle 6px breathing status dot (`#34D399` in dark mode).
///
/// Automatically renders statically under `MediaQuery.disableAnimations` and
/// `TestWidgetsFlutterBinding` so `pumpAndSettle()` never stalls.
class _BreathingStatusDot extends StatefulWidget {
  final Color color;

  const _BreathingStatusDot({required this.color});

  @override
  State<_BreathingStatusDot> createState() => _BreathingStatusDotState();
}

class _BreathingStatusDotState extends State<_BreathingStatusDot>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller;
  bool _animating = false;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 2200),
      value: 0.5,
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final shouldAnimate = !disableAnim && !_isFlutterTestBinding();
    if (shouldAnimate && !_animating) {
      _animating = true;
      _controller.repeat(reverse: true);
    } else if (!shouldAnimate && _animating) {
      _animating = false;
      _controller.stop();
      _controller.value = 0.5;
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 14,
      height: 14,
      child: AnimatedBuilder(
        animation: _controller,
        builder: (context, _) {
          final t = Curves.easeInOut.transform(_controller.value);
          final haloAlpha = 0.16 + 0.24 * t;
          final haloScale = 0.85 + 0.35 * t;
          return Stack(
            alignment: Alignment.center,
            children: [
              Transform.scale(
                scale: haloScale,
                child: Container(
                  width: 11,
                  height: 11,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: widget.color.withValues(alpha: haloAlpha),
                  ),
                ),
              ),
              Container(
                width: 6,
                height: 6,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: widget.color,
                  boxShadow: [
                    BoxShadow(
                      color: widget.color.withValues(alpha: 0.45),
                      blurRadius: 4 + 3 * t,
                    ),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    );
  }
}

/// Full-width champagne-gold metallic capsule primary CTA button.
class _PremiumGoldButton extends StatelessWidget {
  final String label;
  final VoidCallback? onPressed;

  const _PremiumGoldButton({
    required this.label,
    required this.onPressed,
  });

  @override
  Widget build(BuildContext context) {
    return PressableScale(
      enabled: onPressed != null,
      child: SizedBox(
        width: double.infinity,
        height: 50,
        child: ElevatedButton(
          onPressed: onPressed,
          style: ElevatedButton.styleFrom(
            alignment: Alignment.center,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            minimumSize: const Size(44, 50),
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 0),
            backgroundColor: Colors.transparent,
            foregroundColor: IosColors.premiumGoldOnText,
            shadowColor: Colors.transparent,
            elevation: 0,
            shape: const StadiumBorder(),
          ).copyWith(
            overlayColor: const WidgetStatePropertyAll(Colors.transparent),
            backgroundBuilder: (ctx, states, child) {
              final disabled = states.contains(WidgetState.disabled);
              final pressed = states.contains(WidgetState.pressed);
              final p = CelstColors.of(ctx);
              return Opacity(
                opacity: disabled ? 0.45 : 1.0,
                child: DecoratedBox(
                  decoration: ShapeDecoration(
                    shape: const StadiumBorder(),
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: pressed
                          ? const [
                              IosColors.premiumGold,
                              IosColors.premiumGoldDark,
                            ]
                          : const [
                              IosColors.premiumGoldLight,
                              IosColors.premiumGold,
                              IosColors.premiumGoldDark,
                            ],
                      stops: pressed ? const [0.0, 1.0] : const [0.0, 0.56, 1.0],
                    ),
                    shadows: disabled
                        ? null
                        : [
                            BoxShadow(
                              color: IosColors.premiumGold.withValues(
                                alpha: p.isDark ? 0.24 : 0.30,
                              ),
                              blurRadius: pressed ? 10 : 20,
                              offset: Offset(0, pressed ? 4 : 8),
                            ),
                          ],
                  ),
                  child: Stack(
                    fit: StackFit.passthrough,
                    alignment: Alignment.center,
                    children: [
                      Positioned(
                        top: 0,
                        left: 24,
                        right: 24,
                        height: 1,
                        child: IgnorePointer(
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              gradient: LinearGradient(
                                colors: [
                                  Colors.transparent,
                                  Colors.white.withValues(alpha: 0.55),
                                  Colors.transparent,
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                      if (child != null) child,
                    ],
                  ),
                ),
              );
            },
          ),
          child: CelstOpticalText(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: IosText.callout(color: IosColors.premiumGoldOnText).copyWith(
              fontWeight: FontWeight.w700,
              letterSpacing: 0.2,
            ),
          ),
        ),
      ),
    );
  }
}

/// Core physical membership card for active OpenCELST Premium users.
class _PremiumMembershipCard extends StatelessWidget {
  final UserAccount? user;
  final bool isPermanent;
  final int? expiresAt;

  const _PremiumMembershipCard({
    required this.user,
    required this.isPermanent,
    required this.expiresAt,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;
    final statusDotColor = isDark
        ? IosColors.premiumStatusDotDark
        : IosColors.premiumStatusDotLight;
    final statusTextColor = isDark
        ? Colors.white.withValues(alpha: 0.72)
        : p.secondaryLabel;
    final goldTint =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final guardianColor = isDark
        ? IosColors.premiumGold.withValues(alpha: 0.78)
        : IosColors.premiumGoldOnLight.withValues(alpha: 0.88);
    final shape = CelstShape.squircle(IosRadius.lg);

    return DecoratedBox(
      decoration: ShapeDecoration(
        shape: shape,
        shadows: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.56 : 0.08),
            blurRadius: isDark ? 32 : 26,
            spreadRadius: -6,
            offset: const Offset(0, 16),
          ),
          BoxShadow(
            color: IosColors.premiumGold.withValues(alpha: isDark ? 0.07 : 0.12),
            blurRadius: 24,
            spreadRadius: -8,
            offset: const Offset(0, 8),
          ),
        ],
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: CustomPaint(
          painter: _PhysicalCardSurfacePainter(isDark: isDark),
          foregroundPainter: _PhysicalCardRimPainter(isDark: isDark),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(22, 20, 22, 20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Container(
                      width: 34,
                      height: 34,
                      alignment: Alignment.center,
                      decoration: CelstShape.squircleDecoration(
                        radius: IosRadius.xs,
                        gradient: LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: isDark
                              ? const [
                                  IosColors.premiumBrandBadgeDarkStart,
                                  IosColors.premiumBrandBadgeDarkEnd,
                                ]
                              : const [
                                  IosColors.premiumBrandBadgeLightStart,
                                  IosColors.premiumBrandBadgeLightEnd,
                                ],
                        ),
                        side: BorderSide(
                          color: IosColors.premiumGold.withValues(
                            alpha: isDark ? 0.36 : 0.45,
                          ),
                          width: 0.8,
                        ),
                      ),
                      child: Icon(
                        Icons.workspace_premium_rounded,
                        size: 19,
                        color: goldTint,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        'OpenCELST Premium',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.headline(color: primaryText).copyWith(
                          fontWeight: FontWeight.w600,
                          letterSpacing: -0.2,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        _BreathingStatusDot(color: statusDotColor),
                        const SizedBox(width: 4),
                        CelstOpticalText(
                          '已激活',
                          style: IosText.caption1(color: statusTextColor)
                              .copyWith(fontWeight: FontWeight.w500),
                        ),
                      ],
                    ),
                  ],
                ),
                const SizedBox(height: 36),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            isPermanent || expiresAt == null
                                ? '长期有效'
                                : formatProRemaining(expiresAt!),
                            style: IosText.title1(color: primaryText).copyWith(
                              fontWeight: FontWeight.w700,
                              fontFeatures: IosText.tabular,
                              letterSpacing: -0.3,
                            ),
                          ),
                          if (!isPermanent && expiresAt != null) ...[
                            const SizedBox(height: 4),
                            Text(
                              '有效期至 ${_formatDate(expiresAt!)}',
                              style: IosText.caption2(color: secondaryText)
                                  .copyWith(fontFeatures: IosText.tabular),
                            ),
                          ],
                        ],
                      ),
                    ),
                    const SizedBox(width: 12),
                    Column(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        Text(
                          _formatGuardianLabel(user?.userId),
                          style: IosText.caption2(color: guardianColor)
                              .copyWith(
                            fontWeight: FontWeight.w600,
                            fontFeatures: IosText.tabular,
                            letterSpacing: 0.3,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          _formatLitSinceLabel(user?.createdAt),
                          style: IosText.caption2(color: tertiaryText)
                              .copyWith(fontFeatures: IosText.tabular),
                        ),
                      ],
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Opens [ProMembershipPage] directly on top of the current [Navigator] so
/// pressing Back always returns to the previous page rather than the Account tab.
///
/// Returns `true` if the user upgraded from non-Pro to active Pro during this visit.
Future<bool> openProMembershipPage(
  BuildContext context,
  AuthController authController, {
  String? reasonMessage,
  VoidCallback? onStartPractice,
}) {
  return pushProMembershipPage(
    Navigator.of(context),
    authController,
    reasonMessage: reasonMessage,
    onStartPractice: onStartPractice,
  );
}

final Set<NavigatorState> _activeProNavigators = <NavigatorState>{};

/// Pushes [ProMembershipPage] directly onto [navigator] without changing tabs
/// or popping existing routes, so pressing Back always returns to the caller.
///
/// Returns `true` if the user upgraded from non-Pro to active Pro during this visit.
Future<bool> pushProMembershipPage(
  NavigatorState navigator,
  AuthController authController, {
  String? reasonMessage,
  VoidCallback? onStartPractice,
}) async {
  if (!navigator.mounted || _activeProNavigators.contains(navigator)) {
    return false;
  }
  _activeProNavigators.add(navigator);
  final wasPro = authController.user?.isProActive == true;
  try {
    await navigator.push<void>(
      CelstPageRoute<void>(
        builder: (_) => ProMembershipPage(
          authController: authController,
          reasonMessage: reasonMessage,
          onStartPractice: onStartPractice,
        ),
      ),
    );
  } finally {
    _activeProNavigators.remove(navigator);
  }
  return !wasPro && authController.user?.isProActive == true;
}

/// Secondary page for OpenCELST Premium membership (immersive Warm Charcoal + Champagne Gold).
class ProMembershipPage extends StatefulWidget {
  final AuthController authController;
  final String? reasonMessage;
  final VoidCallback? onStartPractice;
  final Future<bool> Function(String url)? onOpenExternalUrl;

  const ProMembershipPage({
    super.key,
    required this.authController,
    this.reasonMessage,
    this.onStartPractice,
    this.onOpenExternalUrl,
  });

  @override
  State<ProMembershipPage> createState() => _ProMembershipPageState();
}

class _ProMembershipPageState extends State<ProMembershipPage>
    with WidgetsBindingObserver {
  bool _restoring = false;
  bool _exiting = false;
  String? _selectedPlanId;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(widget.authController.fetchProPlans());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && mounted) {
      unawaited(widget.authController.fetchProPlans());
    }
  }

  ProPlanOption _resolveSelectedPlan(ProPlansConfig config) {
    if (_selectedPlanId != null) {
      for (final plan in config.plans) {
        if (plan.id == _selectedPlanId) return plan;
      }
    }
    return config.defaultSelectedPlan;
  }

  Future<void> _openPlanActionUrl(BuildContext context, String url) async {
    final opener = widget.onOpenExternalUrl ?? openExternalUrl;
    final launched = await opener(url);
    if (!launched && context.mounted) {
      await Clipboard.setData(ClipboardData(text: url));
      if (!context.mounted) return;
      CelstToast.show(context, '已复制开通链接，请在浏览器中打开');
    }
  }

  IconData _benefitIconFor(String key) => switch (key.toLowerCase()) {
        'library' => Icons.library_books_outlined,
        'sparkles' => Icons.auto_awesome_outlined,
        'infinity' => Icons.all_inclusive_rounded,
        'bolt' => Icons.bolt_rounded,
        'star' => Icons.star_outline_rounded,
        'shield' => Icons.verified_user_outlined,
        _ => Icons.check_circle_outline_rounded,
      };

  IconData _contactIconFor(String key) => switch (key.toLowerCase()) {
        'email' => Icons.email_outlined,
        'wechat' => Icons.chat_bubble_outline_rounded,
        'wechat_alt' => Icons.forum_outlined,
        'qq' => Icons.mark_chat_unread_outlined,
        'phone' => Icons.phone_outlined,
        _ => Icons.link_rounded,
      };

  Future<void> _copyContact(
    BuildContext context,
    String label,
    String value,
  ) async {
    await Clipboard.setData(ClipboardData(text: value));
    if (!context.mounted) return;
    CelstToast.show(context, '已复制$label：$value');
  }

  Future<void> _handleRestorePurchase() async {
    if (_restoring) return;
    setState(() => _restoring = true);
    final ok = await widget.authController.refreshMe();
    if (!mounted) return;
    setState(() => _restoring = false);
    CelstToast.show(
      context,
      ok ? '已同步最新 Premium 权益状态' : '同步失败，请检查网络连接',
    );
  }

  Widget _buildRestorePurchaseButton(CelstPalette p) {
    final isDark = p.isDark;
    final textColor =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final onPressed = _restoring ? null : _handleRestorePurchase;
    return PressableScale(
      enabled: onPressed != null,
      child: SizedBox(
        width: double.infinity,
        height: 44,
        child: OutlinedButton(
          onPressed: onPressed,
          style: OutlinedButton.styleFrom(
            alignment: Alignment.center,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            minimumSize: const Size(44, 44),
            backgroundColor: isDark
                ? Colors.white.withValues(alpha: 0.04)
                : IosColors.premiumCardSurfaceLightTop,
            foregroundColor: textColor,
            side: BorderSide(
              color: IosColors.premiumGold.withValues(
                alpha: isDark ? 0.28 : 0.42,
              ),
              width: 0.8,
            ),
            shape: const StadiumBorder(),
          ).copyWith(
            overlayColor: const WidgetStatePropertyAll(Colors.transparent),
          ),
          child: CelstOpticalText(
            _restoring ? '正在同步' : '恢复购买',
            style: IosText.subheadline(color: textColor)
                .copyWith(fontWeight: FontWeight.w600),
          ),
        ),
      ),
    );
  }

  void _handleStartPractice() {
    if (_exiting) return;
    final route = ModalRoute.of(context);
    if (route != null && !route.isCurrent) return;
    final nav = Navigator.of(context);
    final canPop = nav.canPop();
    if (canPop) {
      _exiting = true;
    }
    widget.onStartPractice?.call();
    if (canPop) {
      nav.pop();
    }
  }

  void _showContactSheet(
    BuildContext context,
    CelstPalette p,
    ProPlansConfig config, {
    ProPlanOption? selectedPlan,
  }) {
    final isDark = p.isDark;
    final titleColor = isDark ? Colors.white : p.label;
    final iconColor = isDark
        ? IosColors.premiumGoldLight.withValues(alpha: 0.90)
        : IosColors.premiumGoldOnLight;
    final iconBg =
        isDark ? IosColors.premiumIconBgDark : IosColors.premiumIconBgLight;
    final trailingColor = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    showCelstSheet<void>(
      context: context,
      builder: (sheetContext) {
        return Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '联系开发者',
                textAlign: TextAlign.center,
                style: IosText.headline(color: titleColor),
              ),
              const SizedBox(height: IosSpacing.s16),
              if (selectedPlan != null) ...[
                CelstGroupedList(
                  dividerIndent: 62.0,
                  children: [
                    CelstGroupedRow(
                      leading: _buildContactLeading(
                        Icons.workspace_premium_rounded,
                        bg: iconBg,
                        color: iconColor,
                      ),
                      title:
                          '${selectedPlan.name} · ${selectedPlan.currency}${selectedPlan.price}',
                      subtitle: selectedPlan.validityLabel,
                      trailing: Icon(
                        Icons.copy_rounded,
                        size: 17,
                        color: trailingColor,
                      ),
                      onTap: () async {
                        final text =
                            '我想开通 OpenCELST Premium（${selectedPlan.name} ${selectedPlan.currency}${selectedPlan.price} / ${selectedPlan.validityLabel}）';
                        await Clipboard.setData(ClipboardData(text: text));
                        if (!sheetContext.mounted) return;
                        CelstToast.show(sheetContext, '已复制开通方案');
                      },
                    ),
                  ],
                ),
                const SizedBox(height: IosSpacing.s12),
              ],
              _buildContactList(sheetContext, p, config, showHeader: false),
            ],
          ),
        );
      },
    );
  }

  Widget _buildThankYouHero(CelstPalette p) {
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final checkColor =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;

    return Column(
      children: [
        const SizedBox(height: 10),
        Container(
          width: 54,
          height: 54,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            gradient: RadialGradient(
              colors: [
                IosColors.premiumGold.withValues(alpha: isDark ? 0.22 : 0.20),
                IosColors.premiumGold.withValues(alpha: 0.04),
              ],
            ),
            border: Border.all(
              color: IosColors.premiumGold.withValues(
                alpha: isDark ? 0.42 : 0.45,
              ),
              width: 1.0,
            ),
            boxShadow: [
              BoxShadow(
                color: IosColors.premiumGold.withValues(
                  alpha: isDark ? 0.24 : 0.18,
                ),
                blurRadius: 28,
                spreadRadius: 2,
              ),
            ],
          ),
          child: Icon(
            Icons.check_rounded,
            size: 26,
            color: checkColor,
          ),
        ),
        const SizedBox(height: 16),
        Text(
          '感谢支持 OpenCELST Premium',
          textAlign: TextAlign.center,
          style: IosText.title3(color: primaryText).copyWith(
            fontWeight: FontWeight.w700,
            letterSpacing: -0.2,
          ),
        ),
        const SizedBox(height: 8),
        FittedBox(
          fit: BoxFit.scaleDown,
          child: Text(
            '你的每一份支持，都在守护这方安静、纯粹的听说考场长久亮灯。\n愿你备考顺利，从容开口。',
            textAlign: TextAlign.center,
            maxLines: 2,
            style: IosText.footnote(color: secondaryText).copyWith(
              height: 1.6,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildBenefitSection(
    CelstPalette p,
    ProPlansConfig config, {
    required bool isPro,
  }) {
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final iconColor = isDark
        ? IosColors.premiumGoldLight.withValues(alpha: 0.90)
        : IosColors.premiumGoldOnLight;
    final iconBg =
        isDark ? IosColors.premiumIconBgDark : IosColors.premiumIconBgLight;
    final surfaceBg = isDark
        ? IosColors.premiumCardSurfaceDark
        : IosColors.premiumCardSurfaceLightTop;
    final borderColor = isDark
        ? Colors.white.withValues(alpha: 0.06)
        : p.borderSubtle;
    final dividerColor = isDark
        ? Colors.white.withValues(alpha: 0.06)
        : p.separator;
    final unlockedColor = isDark
        ? IosColors.premiumGold.withValues(alpha: 0.72)
        : IosColors.premiumGoldOnLight.withValues(alpha: 0.85);

    final items = config.benefits;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(left: 4),
          child: Text(
            'Premium 权益',
            style: IosText.caption1(color: secondaryText).copyWith(
              fontWeight: FontWeight.w600,
              letterSpacing: 0.4,
            ),
          ),
        ),
        const SizedBox(height: 10),
        DecoratedBox(
          decoration: CelstShape.squircleDecoration(
            radius: IosRadius.lg,
            color: surfaceBg,
            side: BorderSide(color: borderColor, width: 0.7),
          ),
          child: Padding(
            padding: const EdgeInsets.symmetric(
              horizontal: IosSpacing.s16,
              vertical: IosSpacing.s16,
            ),
            child: Column(
              children: [
                for (var i = 0; i < items.length; i++) ...[
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.center,
                    children: [
                      Container(
                        width: 36,
                        height: 36,
                        alignment: Alignment.center,
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.xs,
                          color: iconBg,
                        ),
                        child: Icon(
                          _benefitIconFor(items[i].icon),
                          size: 18,
                          color: iconColor,
                        ),
                      ),
                      const SizedBox(width: IosSpacing.s12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              items[i].title,
                              style: IosText.subheadline(color: primaryText)
                                  .copyWith(fontWeight: FontWeight.w600),
                            ),
                            if (items[i].subtitle.isNotEmpty) ...[
                              const SizedBox(height: 2),
                              Text(
                                items[i].subtitle,
                                style: IosText.caption1(color: secondaryText)
                                    .copyWith(height: 1.35),
                              ),
                            ],
                          ],
                        ),
                      ),
                      if (isPro) ...[
                        const SizedBox(width: 8),
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            CelstOpticalText(
                              '已解锁',
                              style: IosText.caption2(color: unlockedColor)
                                  .copyWith(fontWeight: FontWeight.w500),
                            ),
                            const SizedBox(width: 3),
                            Icon(
                              Icons.check_rounded,
                              size: 13,
                              color: unlockedColor,
                            ),
                          ],
                        ),
                      ],
                    ],
                  ),
                  if (i < items.length - 1) ...[
                    const SizedBox(height: 14),
                    Padding(
                      padding: const EdgeInsets.only(left: 48),
                      child: Divider(
                        height: 0.5,
                        thickness: 0.5,
                        color: dividerColor,
                      ),
                    ),
                    const SizedBox(height: 14),
                  ],
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildFooterLink(
    String text, {
    required Color color,
    required VoidCallback onTap,
  }) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 2),
        child: Text(
          text,
          style: IosText.caption2(color: color),
        ),
      ),
    );
  }

  Widget _buildSecondaryGoldButton(
    CelstPalette p, {
    required String label,
    required VoidCallback? onPressed,
  }) {
    final isDark = p.isDark;
    final textColor =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    return PressableScale(
      enabled: onPressed != null,
      child: SizedBox(
        width: double.infinity,
        height: 44,
        child: OutlinedButton(
          onPressed: onPressed,
          style: OutlinedButton.styleFrom(
            alignment: Alignment.center,
            tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            minimumSize: const Size(44, 44),
            backgroundColor: isDark
                ? Colors.white.withValues(alpha: 0.04)
                : IosColors.premiumCardSurfaceLightTop,
            foregroundColor: textColor,
            side: BorderSide(
              color: IosColors.premiumGold.withValues(
                alpha: isDark ? 0.28 : 0.42,
              ),
              width: 0.8,
            ),
            shape: const StadiumBorder(),
          ).copyWith(
            overlayColor: const WidgetStatePropertyAll(Colors.transparent),
          ),
          child: CelstOpticalText(
            label,
            style: IosText.subheadline(color: textColor)
                .copyWith(fontWeight: FontWeight.w600),
          ),
        ),
      ),
    );
  }

  Widget _buildBottomClosing(
    BuildContext context,
    CelstPalette p,
    ProPlansConfig config,
    ProPlanOption selectedPlan, {
    required bool isPermanent,
  }) {
    final isDark = p.isDark;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _PremiumGoldButton(
          label: '开始今日模考',
          onPressed: _handleStartPractice,
        ),
        if (!isPermanent) ...[
          const SizedBox(height: 10),
          _buildSecondaryGoldButton(
            p,
            label: '使用兑换码续费 Premium',
            onPressed: () => showProRedeemDialog(
              context,
              widget.authController,
              proPlansConfig: config,
            ),
          ),
        ],
        const SizedBox(height: 14),
        Center(
          child: _buildFooterLink(
            '联系开发者',
            color: tertiaryText,
            onTap: () => _showContactSheet(context, p, config),
          ),
        ),
      ],
    );
  }

  Widget _buildReasonBanner(CelstPalette p, String message) {
    final isDark = p.isDark;
    final iconColor =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final textColor = isDark ? Colors.white.withValues(alpha: 0.90) : p.label;

    return DecoratedBox(
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.md,
        color: IosColors.premiumGold.withValues(alpha: isDark ? 0.10 : 0.14),
        side: BorderSide(
          color: IosColors.premiumGold.withValues(alpha: isDark ? 0.30 : 0.42),
          width: 0.7,
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: IosSpacing.s16,
          vertical: IosSpacing.s12,
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 1),
              child: Icon(
                Icons.info_outline_rounded,
                size: 17,
                color: iconColor,
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                message,
                style: IosText.footnote(color: textColor).copyWith(height: 1.5),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBadgePill(CelstPalette p, String label, {bool strong = false}) {
    final isDark = p.isDark;
    final tint =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: IosColors.premiumGold.withValues(
          alpha: strong ? (isDark ? 0.22 : 0.20) : (isDark ? 0.14 : 0.14),
        ),
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        border: Border.all(
          color: IosColors.premiumGold.withValues(
            alpha: strong ? (isDark ? 0.48 : 0.50) : (isDark ? 0.30 : 0.34),
          ),
          width: 0.6,
        ),
      ),
      child: Text(
        label,
        style: IosText.caption2(color: tint).copyWith(
          fontWeight: FontWeight.w600,
          fontFeatures: IosText.tabular,
        ),
      ),
    );
  }

  Widget _buildLetterBody(CelstPalette p, ProPlansConfig config) {
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;
    final bodyText =
        isDark ? Colors.white.withValues(alpha: 0.80) : p.textBody;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (config.letterTitle.isNotEmpty) ...[
          Text(
            config.letterTitle,
            style: IosText.subheadline(color: primaryText).copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 8),
        ],
        for (var i = 0; i < config.letterParagraphs.length; i++) ...[
          if (i > 0) const SizedBox(height: 10),
          Text(
            config.letterParagraphs[i],
            style: IosText.footnote(color: bodyText).copyWith(height: 1.65),
          ),
        ],
        if (config.letterSignature.isNotEmpty ||
            config.letterRole.isNotEmpty) ...[
          const SizedBox(height: 14),
          Row(
            children: [
              Expanded(
                child: Text(
                  config.letterSignature,
                  style: IosText.caption1(color: secondaryText).copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (config.letterRole.isNotEmpty)
                Text(
                  config.letterRole,
                  style: IosText.caption2(color: tertiaryText),
                ),
            ],
          ),
        ],
      ],
    );
  }

  bool _hasLetter(ProPlansConfig config) =>
      config.letterTitle.isNotEmpty ||
      config.letterParagraphs.isNotEmpty ||
      config.letterSignature.isNotEmpty ||
      config.letterRole.isNotEmpty;

  Widget _buildLetterCard(CelstPalette p, ProPlansConfig config) {
    final isDark = p.isDark;
    final shape = CelstShape.squircle(IosRadius.lg);

    return DecoratedBox(
      key: const ValueKey('pro-letter-card'),
      decoration: ShapeDecoration(
        shape: shape,
        shadows: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.50 : 0.06),
            blurRadius: 28,
            spreadRadius: -6,
            offset: const Offset(0, 14),
          ),
        ],
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: CustomPaint(
          painter: _PhysicalCardSurfacePainter(isDark: isDark),
          foregroundPainter: _PhysicalCardRimPainter(isDark: isDark),
          child: Padding(
            padding: const EdgeInsets.all(22),
            child: _buildLetterBody(p, config),
          ),
        ),
      ),
    );
  }

  Widget _buildNonProPitchCard(
    CelstPalette p,
    ProPlansConfig config,
    ProPlanOption plan, {
    required bool isExpired,
  }) {
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;
    final goldTint =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final shape = CelstShape.squircle(IosRadius.lg);

    return DecoratedBox(
      key: ValueKey('pro-plan-card-${plan.id}'),
      decoration: ShapeDecoration(
        shape: shape,
        shadows: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.50 : 0.06),
            blurRadius: 28,
            spreadRadius: -6,
            offset: const Offset(0, 14),
          ),
        ],
      ),
      child: ClipPath(
        clipper: ShapeBorderClipper(shape: shape),
        child: CustomPaint(
          painter: _PhysicalCardSurfacePainter(isDark: isDark),
          foregroundPainter: _PhysicalCardRimPainter(isDark: isDark),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 18),
            child: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  alignment: Alignment.center,
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.xs,
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: isDark
                          ? const [
                              IosColors.premiumBrandBadgeDarkStart,
                              IosColors.premiumBrandBadgeDarkEnd,
                            ]
                          : const [
                              IosColors.premiumBrandBadgeLightStart,
                              IosColors.premiumBrandBadgeLightEnd,
                            ],
                    ),
                    side: BorderSide(
                      color: IosColors.premiumGold.withValues(
                        alpha: isDark ? 0.36 : 0.45,
                      ),
                      width: 0.8,
                    ),
                  ),
                  child: Icon(
                    Icons.workspace_premium_rounded,
                    size: 22,
                    color: goldTint,
                  ),
                ),
                const SizedBox(width: IosSpacing.s12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Flexible(
                            child: Text(
                              config.headline,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.title3(color: primaryText)
                                  .copyWith(fontWeight: FontWeight.w700),
                            ),
                          ),
                          if (plan.badge.isNotEmpty) ...[
                            const SizedBox(width: 6),
                            _buildBadgePill(p, plan.badge, strong: true),
                          ],
                        ],
                      ),
                      const SizedBox(height: 2),
                      Text(
                        isExpired ? config.expiredSubtitle : plan.validityLabel,
                        style: IosText.caption1(color: secondaryText)
                            .copyWith(fontFeatures: IosText.tabular),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                Column(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.baseline,
                      textBaseline: TextBaseline.alphabetic,
                      children: [
                        Text(
                          plan.currency,
                          style: IosText.headline(color: goldTint),
                        ),
                        Text(
                          plan.price,
                          style: IosText.largeTitle(color: primaryText)
                              .copyWith(fontFeatures: IosText.tabular),
                        ),
                      ],
                    ),
                    if (plan.originalPrice.isNotEmpty)
                      Text(
                        '${plan.currency}${plan.originalPrice}',
                        style: IosText.caption2(color: tertiaryText).copyWith(
                          decoration: TextDecoration.lineThrough,
                          fontFeatures: IosText.tabular,
                        ),
                      ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildMultiPlanSection(
    CelstPalette p,
    ProPlansConfig config,
    ProPlanOption selectedPlan, {
    required bool isExpired,
  }) {
    final isDark = p.isDark;
    final selectable = config.isSelectionEnabled;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;
    final goldTint =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final surfaceStandard = isDark
        ? IosColors.premiumCardSurfaceDark
        : IosColors.premiumCardSurfaceLightTop;
    final borderStandard = isDark
        ? Colors.white.withValues(alpha: 0.08)
        : p.borderSubtle;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Container(
              width: 38,
              height: 38,
              alignment: Alignment.center,
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.xs,
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: isDark
                      ? const [
                          IosColors.premiumBrandBadgeDarkStart,
                          IosColors.premiumBrandBadgeDarkEnd,
                        ]
                      : const [
                          IosColors.premiumBrandBadgeLightStart,
                          IosColors.premiumBrandBadgeLightEnd,
                        ],
                ),
                side: BorderSide(
                  color: IosColors.premiumGold.withValues(
                    alpha: isDark ? 0.36 : 0.45,
                  ),
                  width: 0.8,
                ),
              ),
              child: Icon(
                Icons.workspace_premium_rounded,
                size: 20,
                color: goldTint,
              ),
            ),
            const SizedBox(width: IosSpacing.s12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    config.headline,
                    style: IosText.title3(color: primaryText).copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    config.resolvedMultiPlanSubtitle(isExpired: isExpired),
                    style: IosText.caption1(color: secondaryText),
                  ),
                ],
              ),
            ),
          ],
        ),
        const SizedBox(height: 16),
        for (var i = 0; i < config.plans.length; i++) ...[
          if (i > 0) const SizedBox(height: 10),
          Builder(
            builder: (context) {
              final plan = config.plans[i];
              final isSelected = selectable && plan.id == selectedPlan.id;
              // Display-only: every plan card is gold. Selectable: only the
              // selected card is gold, the rest stay on the plain surface.
              final isHighlighted = selectable ? isSelected : true;
              final shape = CelstShape.squircle(IosRadius.lg);
              final cardInner = DecoratedBox(
                key: selectable
                    ? null
                    : ValueKey('pro-plan-card-${plan.id}'),
                decoration: ShapeDecoration(
                  shape: shape,
                  color: isHighlighted ? null : surfaceStandard,
                  gradient: isHighlighted
                      ? LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: isDark
                              ? [
                                  IosColors.premiumCardSurfaceDarkTop,
                                  IosColors.premiumGold.withValues(
                                    alpha: isSelected ? 0.14 : 0.10,
                                  ),
                                ]
                              : [
                                  IosColors.premiumCardSurfaceLightTop,
                                  IosColors.premiumGold.withValues(
                                    alpha: isSelected ? 0.12 : 0.08,
                                  ),
                                ],
                        )
                      : null,
                  shadows: isSelected
                      ? [
                          BoxShadow(
                            color: IosColors.premiumGold.withValues(
                              alpha: isDark ? 0.18 : 0.16,
                            ),
                            blurRadius: 20,
                            spreadRadius: -4,
                            offset: const Offset(0, 8),
                          ),
                        ]
                      : null,
                ),
                child: Container(
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.lg,
                    side: BorderSide(
                      color: isSelected
                          ? IosColors.premiumGold.withValues(
                              alpha: isDark ? 0.65 : 0.72,
                            )
                          : (isHighlighted
                              ? IosColors.premiumGold.withValues(
                                  alpha: isDark ? 0.36 : 0.45,
                                )
                              : borderStandard),
                      width: isSelected ? 1.2 : (isHighlighted ? 0.9 : 0.7),
                    ),
                  ),
                  padding: EdgeInsets.symmetric(
                    horizontal: selectable ? 18 : 20,
                    vertical: 16,
                  ),
                  child: Row(
                    children: [
                      if (selectable) ...[
                        Container(
                          key: ValueKey('pro-plan-radio-${plan.id}'),
                          width: 22,
                          height: 22,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            color: isSelected
                                ? IosColors.premiumGold
                                : Colors.transparent,
                            border: Border.all(
                              color: isSelected
                                  ? IosColors.premiumGold
                                  : (isDark
                                      ? Colors.white.withValues(alpha: 0.28)
                                      : p.tertiaryLabel),
                              width: 1.4,
                            ),
                          ),
                          child: isSelected
                              ? const Icon(
                                  Icons.check_rounded,
                                  size: 14,
                                  color: IosColors.premiumGoldOnText,
                                )
                              : null,
                        ),
                        const SizedBox(width: 14),
                      ],
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Wrap(
                              crossAxisAlignment: WrapCrossAlignment.center,
                              spacing: 8,
                              runSpacing: 4,
                              children: [
                                Text(
                                  plan.name,
                                  style: IosText.headline(
                                    color: primaryText,
                                  ).copyWith(fontWeight: FontWeight.w700),
                                ),
                                if (plan.badge.isNotEmpty)
                                  _buildBadgePill(
                                    p,
                                    plan.badge,
                                    strong: isHighlighted,
                                  ),
                              ],
                            ),
                            const SizedBox(height: 3),
                            Text(
                              plan.validityLabel,
                              style: IosText.caption1(color: secondaryText)
                                  .copyWith(fontFeatures: IosText.tabular),
                            ),
                            if (plan.description.isNotEmpty) ...[
                              const SizedBox(height: 2),
                              Text(
                                plan.description,
                                style: IosText.caption2(color: tertiaryText),
                              ),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(width: 12),
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          Row(
                            crossAxisAlignment: CrossAxisAlignment.baseline,
                            textBaseline: TextBaseline.alphabetic,
                            children: [
                              Text(
                                plan.currency,
                                style: IosText.subheadline(color: goldTint)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                              Text(
                                plan.price,
                                style: IosText.title1(color: primaryText)
                                    .copyWith(
                                  fontWeight: FontWeight.w700,
                                  fontFeatures: IosText.tabular,
                                ),
                              ),
                            ],
                          ),
                          if (plan.originalPrice.isNotEmpty)
                            Text(
                              '${plan.currency}${plan.originalPrice}',
                              style:
                                  IosText.caption2(color: tertiaryText).copyWith(
                                decoration: TextDecoration.lineThrough,
                                fontFeatures: IosText.tabular,
                              ),
                            ),
                        ],
                      ),
                    ],
                  ),
                ),
              );
              if (!selectable) {
                return cardInner;
              }
              return PressableScale(
                child: GestureDetector(
                  key: ValueKey('pro-plan-card-${plan.id}'),
                  behavior: HitTestBehavior.opaque,
                  onTap: () {
                    if (_selectedPlanId != plan.id) {
                      setState(() => _selectedPlanId = plan.id);
                    }
                  },
                  child: cardInner,
                ),
              );
            },
          ),
        ],
      ],
    );
  }

  Widget _buildContactLeading(
    IconData icon, {
    required Color bg,
    required Color color,
  }) {
    return Container(
      width: 34,
      height: 34,
      alignment: Alignment.center,
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.xs,
        color: bg,
      ),
      child: Icon(icon, size: 17, color: color),
    );
  }

  Widget _buildContactList(
    BuildContext context,
    CelstPalette p,
    ProPlansConfig config, {
    bool showHeader = true,
  }) {
    final isDark = p.isDark;
    final iconColor = isDark
        ? IosColors.premiumGoldLight.withValues(alpha: 0.90)
        : IosColors.premiumGoldOnLight;
    final iconBg =
        isDark ? IosColors.premiumIconBgDark : IosColors.premiumIconBgLight;
    final trailingColor = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;

    return CelstGroupedList(
      header: showHeader ? '联系获取兑换码' : null,
      dividerIndent: 62.0,
      children: [
        for (final contact in config.contacts)
          CelstGroupedRow(
            leading: _buildContactLeading(
              _contactIconFor(contact.icon),
              bg: iconBg,
              color: iconColor,
            ),
            title: contact.title,
            subtitle: contact.subtitle,
            trailing: Icon(Icons.copy_rounded, size: 17, color: trailingColor),
            onTap: () => _copyContact(
              context,
              contact.copyLabel,
              contact.copyValue,
            ),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final isDark = p.isDark;
    final desktop = isDesktopLandscape(context);
    final maxW = desktop ? 720.0 : 520.0;
    final safeBottom = MediaQuery.paddingOf(context).bottom;
    final canvasColor =
        isDark ? IosColors.premiumCanvasDark : IosColors.premiumCanvasLight;
    final backIconColor = isDark
        ? Colors.white.withValues(alpha: 0.78)
        : p.secondaryLabel;
    final titleColor =
        isDark ? Colors.white.withValues(alpha: 0.92) : p.label;

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: celstSystemUiOverlayStyle(
        isDark ? Brightness.dark : Brightness.light,
      ),
      child: Scaffold(
        backgroundColor: canvasColor,
        body: Stack(
          children: [
            Positioned.fill(
              child: IgnorePointer(
                child: CustomPaint(
                  painter: _PremiumAmbientGlowPainter(isDark: isDark),
                ),
              ),
            ),
            Column(
              children: [
                AccountSubpageHeader(
                  title: 'OpenCELST Premium',
                  transparent: true,
                  backIconColor: backIconColor,
                  titleColor: titleColor,
                ),
                Expanded(
                  child: AnimatedBuilder(
                    animation: widget.authController,
                    builder: (context, _) {
                      final user = widget.authController.user;
                      final plansConfig = widget.authController.proPlansConfig;
                      final selectable = plansConfig.isSelectionEnabled;
                      final selectedPlan = _resolveSelectedPlan(plansConfig);
                      final rawAction = selectable
                          ? plansConfig.selectionAction
                          : 'redeem';
                      final actionUrl = rawAction == 'url'
                          ? plansConfig.resolvedActionUrlFor(selectedPlan)
                          : '';
                      final effectiveAction =
                          (rawAction == 'url' && actionUrl.isEmpty)
                              ? 'redeem'
                              : rawAction;
                      final primaryCtaLabel =
                          plansConfig.resolvedPrimaryCtaLabel(
                        selectedPlan: selectable ? selectedPlan : null,
                      );
                      final isPro = user?.isProActive == true;
                      final isPermanent = user?.proPermanent == true;
                      final expiresAt = user?.proExpiresAt;
                      final isExpired = !isPro &&
                          (user?.proStatus == 'expired' ||
                              (expiresAt != null &&
                                  expiresAt <=
                                      DateTime.now().millisecondsSinceEpoch ~/
                                          1000));

                      final innerContent = Align(
                        alignment: Alignment.topCenter,
                        child: ConstrainedBox(
                          constraints: BoxConstraints(maxWidth: maxW),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              if (isPro) ...[
                                _buildThankYouHero(p),
                                const SizedBox(height: 26),
                                _PremiumMembershipCard(
                                  user: user,
                                  isPermanent: isPermanent,
                                  expiresAt: expiresAt,
                                ),
                                const SizedBox(height: 22),
                                _buildBenefitSection(
                                  p,
                                  plansConfig,
                                  isPro: true,
                                ),
                                const SizedBox(height: 28),
                                const Spacer(),
                                _buildBottomClosing(
                                  context,
                                  p,
                                  plansConfig,
                                  selectedPlan,
                                  isPermanent: isPermanent,
                                ),
                              ] else ...[
                                const SizedBox(height: 6),
                                if (widget.reasonMessage != null &&
                                    widget.reasonMessage!
                                        .trim()
                                        .isNotEmpty) ...[
                                  _buildReasonBanner(
                                    p,
                                    widget.reasonMessage!.trim(),
                                  ),
                                  const SizedBox(height: 14),
                                ],
                                if (_hasLetter(plansConfig)) ...[
                                  _buildLetterCard(p, plansConfig),
                                  const SizedBox(height: 18),
                                ],
                                if (plansConfig.plans.length > 1)
                                  _buildMultiPlanSection(
                                    p,
                                    plansConfig,
                                    selectedPlan,
                                    isExpired: isExpired,
                                  )
                                else
                                  _buildNonProPitchCard(
                                    p,
                                    plansConfig,
                                    selectedPlan,
                                    isExpired: isExpired,
                                  ),
                                const SizedBox(height: 18),
                                _buildBenefitSection(
                                  p,
                                  plansConfig,
                                  isPro: false,
                                ),
                                const SizedBox(height: 18),
                                _buildContactList(
                                  context,
                                  p,
                                  plansConfig,
                                ),
                                const SizedBox(height: 20),
                                _PremiumGoldButton(
                                  label: primaryCtaLabel,
                                  onPressed: switch (effectiveAction) {
                                    'contact' => () => _showContactSheet(
                                          context,
                                          p,
                                          plansConfig,
                                          selectedPlan: selectedPlan,
                                        ),
                                    'url' => () => _openPlanActionUrl(
                                          context,
                                          actionUrl,
                                        ),
                                    _ => () => showProRedeemDialog(
                                          context,
                                          widget.authController,
                                          proPlansConfig: plansConfig,
                                          selectedPlan:
                                              selectable ? selectedPlan : null,
                                        ),
                                  },
                                ),
                                if (effectiveAction != 'redeem') ...[
                                  const SizedBox(height: 10),
                                  _buildSecondaryGoldButton(
                                    p,
                                    label: '输入兑换码开通 Premium',
                                    onPressed: () => showProRedeemDialog(
                                      context,
                                      widget.authController,
                                      proPlansConfig: plansConfig,
                                      selectedPlan:
                                          selectable ? selectedPlan : null,
                                    ),
                                  ),
                                ],
                                if (isExpired) ...[
                                  const SizedBox(height: 10),
                                  _buildRestorePurchaseButton(p),
                                ],
                              ],
                            ],
                          ),
                        ),
                      );

                      return ScrollConfiguration(
                        behavior: ScrollConfiguration.of(context)
                            .copyWith(scrollbars: false),
                        child: CustomScrollView(
                          physics: const BouncingScrollPhysics(),
                          slivers: [
                            SliverPadding(
                              padding: EdgeInsets.fromLTRB(
                                desktop ? 24 : 20,
                                8,
                                desktop ? 24 : 20,
                                safeBottom + 20,
                              ),
                              sliver: isPro
                                  ? SliverFillRemaining(
                                      hasScrollBody: false,
                                      child: innerContent,
                                    )
                                  : SliverToBoxAdapter(
                                      child: innerContent,
                                    ),
                            ),
                          ],
                        ),
                      );
                    },
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
