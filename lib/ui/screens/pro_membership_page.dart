import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/auth/account_models.dart';
import '../../core/auth/auth_controller.dart';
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

  const ProMembershipPage({
    super.key,
    required this.authController,
    this.reasonMessage,
    this.onStartPractice,
  });

  @override
  State<ProMembershipPage> createState() => _ProMembershipPageState();
}

class _ProMembershipPageState extends State<ProMembershipPage> {
  bool _restoring = false;
  bool _exiting = false;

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

  void _showContactSheet(BuildContext context, CelstPalette p) {
    final isDark = p.isDark;
    final titleColor = isDark ? Colors.white : p.label;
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
              _buildContactList(sheetContext, p, showHeader: false),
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

  Widget _buildBenefitSection(CelstPalette p, {required bool isPro}) {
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

    const items = <(IconData, String, String)>[
      (
        Icons.library_books_outlined,
        '全部 48 套历年真题与 .zip 导入',
        '完整覆盖近年广东高考听说真题与自定义题包',
      ),
      (
        Icons.auto_awesome_outlined,
        '无限次 AI 模拟卷与专项特训',
        '随时按需生成贴合考纲的模拟卷与分题型练习',
      ),
      (
        Icons.all_inclusive_rounded,
        '每日无限次全真模考与练习',
        '不限次数完整模拟人机对话全流程并保存记录',
      ),
    ];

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
                        child: Icon(items[i].$1, size: 18, color: iconColor),
                      ),
                      const SizedBox(width: IosSpacing.s12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              items[i].$2,
                              style: IosText.subheadline(color: primaryText)
                                  .copyWith(fontWeight: FontWeight.w600),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              items[i].$3,
                              style: IosText.caption1(color: secondaryText)
                                  .copyWith(height: 1.35),
                            ),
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

  Widget _buildBottomClosing(
    BuildContext context,
    CelstPalette p, {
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
          SizedBox(
            width: double.infinity,
            height: 44,
            child: OutlinedButton(
              onPressed: () => showProRedeemDialog(
                context,
                widget.authController,
              ),
              style: OutlinedButton.styleFrom(
                alignment: Alignment.center,
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                minimumSize: const Size(44, 44),
                backgroundColor: isDark
                    ? Colors.white.withValues(alpha: 0.04)
                    : IosColors.premiumCardSurfaceLightTop,
                foregroundColor: isDark
                    ? IosColors.premiumGoldLight
                    : IosColors.premiumGoldOnLight,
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
                '使用兑换码续费 Premium',
                style: IosText.subheadline(
                  color: isDark
                      ? IosColors.premiumGoldLight
                      : IosColors.premiumGoldOnLight,
                ).copyWith(fontWeight: FontWeight.w600),
              ),
            ),
          ),
        ],
        const SizedBox(height: 14),
        Center(
          child: _buildFooterLink(
            '联系开发者',
            color: tertiaryText,
            onTap: () => _showContactSheet(context, p),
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

  Widget _buildNonProPitchCard(CelstPalette p, {required bool isExpired}) {
    final isDark = p.isDark;
    final primaryText = isDark ? Colors.white : p.label;
    final secondaryText = isDark
        ? IosColors.premiumSecondaryTextDark
        : IosColors.premiumSecondaryTextLight;
    final tertiaryText = isDark
        ? IosColors.premiumTertiaryTextDark
        : IosColors.premiumTertiaryTextLight;
    final bodyText = isDark
        ? Colors.white.withValues(alpha: 0.80)
        : p.textBody;
    final goldTint =
        isDark ? IosColors.premiumGoldLight : IosColors.premiumGoldOnLight;
    final shape = CelstShape.squircle(IosRadius.lg);

    return DecoratedBox(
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
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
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
                          Text(
                            'OpenCELST Premium',
                            style: IosText.title3(color: primaryText).copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            isExpired
                                ? '原权益已到期，欢迎继续同行'
                                : '有效期至 2027.3.31',
                            style: IosText.caption1(color: secondaryText)
                                .copyWith(fontFeatures: IosText.tabular),
                          ),
                        ],
                      ),
                    ),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.baseline,
                      textBaseline: TextBaseline.alphabetic,
                      children: [
                        Text(
                          '¥',
                          style: IosText.headline(color: goldTint),
                        ),
                        Text(
                          '12',
                          style: IosText.largeTitle(color: primaryText)
                              .copyWith(fontFeatures: IosText.tabular),
                        ),
                      ],
                    ),
                  ],
                ),
                const SizedBox(height: 18),
                Text(
                  '致每一位并肩前行的备考者',
                  style: IosText.subheadline(color: primaryText).copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  'OpenCELST 诞生于一个简单的念头：让每一位面对广东高考英语听说的同学，都能拥有一套顺手、安静、贴近考场的练习工具。本项目为独立运作的非公益项目，由开发者持续打磨与维护，与任何官方考试机构无隶属关系。',
                  style: IosText.footnote(color: bodyText).copyWith(
                    height: 1.65,
                  ),
                ),
                const SizedBox(height: 10),
                Text(
                  '系统的稳定运行离不开实打实的持续投入。云端服务器的日常运转、语音评测与大模型 API 的每一次调用、域名与带宽开销，以及长期的版本维护，都需要承担真实的运行成本。',
                  style: IosText.footnote(color: bodyText).copyWith(
                    height: 1.65,
                  ),
                ),
                const SizedBox(height: 10),
                Text(
                  '为了保障这方小小的考场稳定运转并持续更新，我们为希望开通 Premium 的同学提供 12 元权益方案，有效期延续至 2027 年 3 月 31 日（除特殊说明外，会员天数可自动叠加）；若你暂时只需使用基础免费额度，我们同样欢迎你安心练习。',
                  style: IosText.footnote(color: bodyText).copyWith(
                    height: 1.65,
                  ),
                ),
                const SizedBox(height: 14),
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Evander Y. Zhao & Kevin Lin',
                        style: IosText.caption1(color: secondaryText).copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    Text(
                      'OpenCELST 创始人',
                      style: IosText.caption2(color: tertiaryText),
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
    CelstPalette p, {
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
        CelstGroupedRow(
          leading: _buildContactLeading(
            Icons.email_outlined,
            bg: iconBg,
            color: iconColor,
          ),
          title: '邮箱联系',
          subtitle: 'support@opencelst.cv',
          trailing: Icon(Icons.copy_rounded, size: 17, color: trailingColor),
          onTap: () => _copyContact(context, '邮箱', 'support@opencelst.cv'),
        ),
        CelstGroupedRow(
          leading: _buildContactLeading(
            Icons.chat_bubble_outline_rounded,
            bg: iconBg,
            color: iconColor,
          ),
          title: '开发者微信',
          subtitle: '13417147621 (Evander Y. Zhao)',
          trailing: Icon(Icons.copy_rounded, size: 17, color: trailingColor),
          onTap: () => _copyContact(context, '微信号', '13417147621'),
        ),
        CelstGroupedRow(
          leading: _buildContactLeading(
            Icons.forum_outlined,
            bg: iconBg,
            color: iconColor,
          ),
          title: '开发者微信',
          subtitle: '13417093336 (Kevin Lin)',
          trailing: Icon(Icons.copy_rounded, size: 17, color: trailingColor),
          onTap: () => _copyContact(context, '微信号', '13417093336'),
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
                      final isPro = user?.isProActive == true;
                      final isPermanent = user?.proPermanent == true;
                      final expiresAt = user?.proExpiresAt;
                      final isExpired = !isPro &&
                          (user?.proStatus == 'expired' ||
                              (expiresAt != null &&
                                  expiresAt <=
                                      DateTime.now().millisecondsSinceEpoch ~/
                                          1000));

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
                              sliver: SliverFillRemaining(
                                hasScrollBody: false,
                                child: Align(
                                  alignment: Alignment.topCenter,
                                  child: ConstrainedBox(
                                    constraints: BoxConstraints(maxWidth: maxW),
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.stretch,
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
                                          _buildBenefitSection(p, isPro: true),
                                          const SizedBox(height: 28),
                                          const Spacer(),
                                          _buildBottomClosing(
                                            context,
                                            p,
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
                                          _buildNonProPitchCard(
                                            p,
                                            isExpired: isExpired,
                                          ),
                                          const SizedBox(height: 18),
                                          _buildBenefitSection(p, isPro: false),
                                          const SizedBox(height: 18),
                                          _buildContactList(context, p),
                                          const SizedBox(height: 20),
                                          _PremiumGoldButton(
                                            label: '输入兑换码开通 Premium',
                                            onPressed: () =>
                                                showProRedeemDialog(
                                              context,
                                              widget.authController,
                                            ),
                                          ),
                                          if (isExpired) ...[
                                            const SizedBox(height: 10),
                                            _buildRestorePurchaseButton(p),
                                          ],
                                        ],
                                      ],
                                    ),
                                  ),
                                ),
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
