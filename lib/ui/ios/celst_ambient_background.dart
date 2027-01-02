import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import '../theme/celst_theme.dart';
import '../theme/desktop_perf.dart';
import '../theme/featured_theme.dart';
import '../theme/theme_controller.dart';
import 'universal_particle_layer.dart';
import 'vector_draw_engine.dart';
import '../theme/ios_tokens.dart';

/// Determines whether ambient fireworks should render for the active [palette].
@visibleForTesting
bool resolveAmbientFireworksEnabled(
  CelstPalette palette, {
  required bool running,
}) {
  if (!running) return false;
  final fwConfig = palette.featuredFireworks;
  if (fwConfig != null) {
    return fwConfig.enabled;
  }
  final effects = {for (final e in palette.featuredThemeEffects) e.toLowerCase()};
  if (palette.featuredExplicitEffects) {
    return effects.contains('fireworks');
  }
  final motif = (palette.featuredThemeMotif ?? '').toLowerCase();
  final themeIdNewYear = palette.featuredThemeId?.contains('new_year') ?? false;
  final newYear = motif.contains('new_year') || themeIdNewYear;
  return effects.contains('fireworks') || motif.contains('fireworks') || newYear;
}

/// Soft iOS mesh/blob ambient gradient background with subtle anti-banding noise.
///
/// Uses a continuous monotonic [Ticker] accumulating real elapsed seconds so
/// organic drift and seasonal ambient effects never repeat mechanically.
///
/// Seasonal layers are driven dynamically by the server-fetched featured theme
/// (`featuredThemeMotif` / `featuredThemeEffects`, with a `featuredThemeId`
/// fallback): hanging palace lanterns, floating sky lanterns, rising embers and
/// New Year fireworks. Stays completely static on exam/recording/report flows
/// when [animate] is false or `MediaQuery.disableAnimations` is true; moving
/// firework shells are skipped entirely in that state so focus is never
/// distracted.
class CelstAmbientBackground extends StatefulWidget {
  final Widget child;
  final bool animate;

  const CelstAmbientBackground({
    super.key,
    required this.child,
    this.animate = true,
  });

  @override
  State<CelstAmbientBackground> createState() => _CelstAmbientBackgroundState();
}

/// Warm-start offset so a firework is already blooming the moment the app opens.
const double _kWarmStartSec = 2.4;

/// Ambient repaint cap. The mesh/fireworks layer is full-window and every
/// repaint also re-runs the backdrop blurs above it; at display refresh rate
/// that saturates the raster thread on large desktop windows (Windows/Linux
/// especially), queueing mouse clicks behind frames. The ambient motion is
/// slow, so 30 fps is visually identical while halving that work.
const double _kAmbientMinFrameIntervalSec = 1.0 / 30.0;

class _CelstAmbientBackgroundState extends State<CelstAmbientBackground>
    with SingleTickerProviderStateMixin {
  late final Ticker _ticker;
  final ValueNotifier<double> _elapsed = ValueNotifier<double>(0.0);
  Duration _lastTick = Duration.zero;
  double _pendingDt = 0.0;
  bool _running = false;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_onTick);
  }

  void _onTick(Duration elapsed) {
    if (_lastTick == Duration.zero) {
      _lastTick = elapsed;
      return;
    }
    final dt = (elapsed - _lastTick).inMicroseconds / 1000000.0;
    _lastTick = elapsed;
    if (dt > 0 && dt < 0.5) {
      _pendingDt += dt;
      final minInterval = isLowEffectsDesktop ? (1.0 / 20.0) : _kAmbientMinFrameIntervalSec;
      if (_pendingDt >= minInterval) {
        _elapsed.value += _pendingDt;
        _pendingDt = 0.0;
      }
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncAnimation();
  }

  @override
  void didUpdateWidget(covariant CelstAmbientBackground oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.animate != widget.animate) {
      _syncAnimation();
    }
  }

  void _syncAnimation() {
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    // Backdrop blur is already disabled on Windows (GlassQuality.reduced), so a
    // throttled 20fps RepaintBoundary ambient ticker keeps fireworks & particles
    // alive without starving pointer input.
    final shouldRun = widget.animate && !disableAnim;
    if (shouldRun && !_running) {
      _running = true;
      _lastTick = Duration.zero;
      _pendingDt = 0.0;
      if (_elapsed.value == 0.0) {
        _elapsed.value = _kWarmStartSec;
      }
      _ticker.start();
    } else if (!shouldRun && _running) {
      _running = false;
      _ticker.stop();
      _lastTick = Duration.zero;
      _pendingDt = 0.0;
    }
  }

  @override
  void dispose() {
    _ticker.dispose();
    _elapsed.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final motif = (p.featuredThemeMotif ?? '').toLowerCase();
    final effects = {for (final e in p.featuredThemeEffects) e.toLowerCase()};
    final explicit = p.featuredExplicitEffects;
    final themeId = (p.featuredThemeId ?? '').toLowerCase();
    final newYear = !explicit &&
        (motif.contains('new_year') || themeId.contains('new_year'));

    final showLanterns = effects.contains('lanterns') || newYear;
    final showEmbers =
        effects.contains('embers') ||
        effects.contains('lanterns') ||
        newYear;
    final showFireworks = resolveAmbientFireworksEnabled(p, running: _running);
    final showSnow = effects.contains('snow') ||
        (!explicit &&
            (motif.contains('snow') || motif.contains('winter')));
    final showPetals = effects.contains('petals') ||
        (!explicit &&
            (motif.contains('sakura') ||
                motif.contains('petal') ||
                motif.contains('spring')));
    final showStars = effects.contains('stars') ||
        (!explicit &&
            (motif.contains('star') ||
                motif.contains('moon') ||
                motif.contains('autumn') ||
                motif.contains('aurora')));
    final showAurora = effects.contains('aurora') ||
        (!explicit && motif.contains('aurora'));
    final showConfetti = effects.contains('confetti') ||
        (!explicit &&
            (motif.contains('confetti') ||
                motif.contains('gala') ||
                motif.contains('gaokao')));
    final showBubbles = effects.contains('bubbles') ||
        (!explicit &&
            (motif.contains('ocean') ||
                motif.contains('summer') ||
                motif.contains('bubble')));

    final bgConfig = p.featuredBackground;
    final bgImageUrl = bgConfig?.urlForBrightness(p.isDark);
    final inTestBinding = WidgetsBinding.instance.runtimeType
        .toString()
        .contains('TestWidgetsFlutterBinding');
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;

    return Stack(
      fit: StackFit.expand,
      children: [
        IgnorePointer(
          child: RepaintBoundary(
            key: const ValueKey('celst-ambient-mesh'),
            child: ValueListenableBuilder<double>(
              valueListenable: _elapsed,
              builder: (context, elapsedSec, _) {
                return CustomPaint(
                  painter: _AmbientMeshPainter(
                    elapsedSec: elapsedSec,
                    isDark: p.isDark,
                    baseBg: p.canvasBg,
                    blue: p.ambientBlob1 ?? p.accent,
                    indigo: p.ambientBlob2 ?? p.indigo,
                    teal: p.ambientBlob3 ?? p.teal,
                    accent4: p.ambientBlob4 ??
                        (p.isDark ? IosColors.brandBlue : p.pink),
                    showLanterns: showLanterns,
                    showEmbers: showEmbers,
                    showFireworks: showFireworks,
                    showSnow: showSnow,
                    showPetals: showPetals,
                    showStars: showStars,
                    showAurora: showAurora,
                    showConfetti: showConfetti,
                    showBubbles: showBubbles,
                    animateEffects: _running,
                    fireworksConfig: p.featuredFireworks,
                    particlesConfig: p.featuredParticles,
                    crimsonBase: p.isDark
                        ? IosColors.systemRedDark
                        : IosColors.systemRedLight,
                    amberBase: p.isDark
                        ? IosColors.systemOrangeDark
                        : IosColors.systemOrangeLight,
                    accentBase: p.accent,
                  ),
                  isComplex: true,
                  willChange: _running,
                );
              },
            ),
          ),
        ),
        if (bgConfig != null && bgImageUrl != null && !inTestBinding)
          IgnorePointer(
            key: const ValueKey('celst-ambient-featured-bg'),
            child: AnimatedSwitcher(
              duration: disableAnim
                  ? Duration.zero
                  : const Duration(milliseconds: 350),
              child: Opacity(
                key: ValueKey('featured-bg-${p.isDark}-$bgImageUrl'),
                opacity: p.isDark ? bgConfig.opacityDark : bgConfig.opacityLight,
                child: Image.network(
                  bgImageUrl,
                  fit: BoxFit.cover,
                  width: double.infinity,
                  height: double.infinity,
                  gaplessPlayback: true,
                  errorBuilder: (_, __, ___) => const SizedBox.shrink(),
                ),
              ),
            ),
          ),
        Builder(builder: (ctx) {
          final ft = ThemeControllerScope.maybeOf(ctx)?.activeFeaturedTheme;
          final rawCanvas = ft != null && ft.customCanvas.isNotEmpty
              ? ft.customCanvas
              : p.featuredCustomCanvas;
          final canvasItems = <CustomCanvasItem>[];
          for (final raw in rawCanvas) {
            final item = CustomCanvasItem.fromJson(raw);
            if (item != null) canvasItems.add(item);
          }

          final specs = <ParticleSpec>[];
          final rawLayers = ft != null && ft.particleLayers.isNotEmpty
              ? ft.particleLayers
              : p.featuredParticleLayers;
          for (final raw in rawLayers) {
            final s = ParticleSpec.fromJson(raw, isDark: p.isDark);
            if (s != null && !specs.contains(s)) specs.add(s);
          }
          final singleMap = ft?.particleSpec ?? p.featuredParticleSpec;
          if (singleMap != null) {
            final s = ParticleSpec.fromJson(singleMap, isDark: p.isDark);
            if (s != null && !specs.contains(s)) specs.add(s);
          }

          if (canvasItems.isEmpty && specs.isEmpty) {
            return const SizedBox.shrink();
          }

          return Positioned.fill(
            child: IgnorePointer(
              child: RepaintBoundary(
                child: ValueListenableBuilder<double>(
                  valueListenable: _elapsed,
                  builder: (_, elapsed, __) => Stack(
                    fit: StackFit.expand,
                    children: [
                      if (canvasItems.isNotEmpty)
                        CustomPaint(
                          painter: CustomScenePainter(
                            items: canvasItems,
                            elapsedSec: elapsed,
                            isDark: p.isDark,
                          ),
                        ),
                      for (final spec in specs)
                        CustomPaint(
                          painter: UniversalParticlePainter(
                            spec: spec,
                            elapsedSec: elapsed,
                          ),
                        ),
                    ],
                  ),
                ),
              ),
            ),
          );
        }),
        KeyedSubtree(
          key: const ValueKey('celst-ambient-child'),
          child: widget.child,
        ),
      ],
    );
  }
}

class _HangingLanternSpec {
  final double fx;
  final double cordLen;
  final double scale;
  final double phase;
  final double freq;

  const _HangingLanternSpec({
    required this.fx,
    required this.cordLen,
    required this.scale,
    required this.phase,
    required this.freq,
  });
}

class _SkyLanternSpec {
  final double fx;
  final double speed;
  final double scale;
  final double phase;
  final double driftAmp;
  final double driftFreq;
  final double startOffset;

  const _SkyLanternSpec({
    required this.fx,
    required this.speed,
    required this.scale,
    required this.phase,
    required this.driftAmp,
    required this.driftFreq,
    required this.startOffset,
  });
}

class _EmberSpec {
  final double fx;
  final double speed;
  final double radius;
  final double phase;
  final double driftAmp;
  final double driftFreq;
  final double flickerFreq;
  final double startOffset;

  const _EmberSpec({
    required this.fx,
    required this.speed,
    required this.radius,
    required this.phase,
    required this.driftAmp,
    required this.driftFreq,
    required this.flickerFreq,
    required this.startOffset,
  });
}

/// One independent firework launch slot. Periods are mutually incommensurate
/// (golden-ratio / square-root derived) so bursts never align synchronously.
class _FireworkSpec {
  final double fx;
  final double fy;
  final double launchFx;
  final double period;
  final double offset;
  final double radius;
  final int sparks;
  final int palette;
  final double seed;
  final bool wideOnly;

  const _FireworkSpec({
    required this.fx,
    required this.fy,
    required this.launchFx,
    required this.period,
    required this.offset,
    required this.radius,
    required this.sparks,
    required this.palette,
    required this.seed,
    required this.wideOnly,
  });
}

class _FireworkPalette {
  final Color primary;
  final Color secondary;
  final Color glitter;

  const _FireworkPalette({
    required this.primary,
    required this.secondary,
    required this.glitter,
  });
}

const double _kPhi = 1.6180339;
const double _kSqrt5 = 2.2360679;
const double _kTwoPi = 2 * math.pi;

double _organicWave(double t, double freqBase, double phase) {
  return math.sin(t * freqBase + phase) * 0.52 +
      math.sin(t * freqBase * _kPhi + phase * 1.7 + 1.3) * 0.30 +
      math.sin(t * freqBase * _kSqrt5 + phase * 2.3 + 2.9) * 0.18;
}

double _organicGlow(double t, double freqBase, double phase) {
  return (0.5 + 0.5 * _organicWave(t, freqBase, phase)).clamp(0.0, 1.0);
}

/// Deterministic pseudo-random value in [0, 1) for a cycle/spark index.
double _hash01(int n, double seed) {
  final v = math.sin(n * 12.9898 + seed * 78.233) * 43758.5453;
  return v - v.floorToDouble();
}

/// Firework cycle phase boundaries.
const double _kFwAscentEnd = 0.24;
const double _kFwBloomEnd = 0.72;

/// Linear air-drag coefficient for burst sparks.
const double _kFwDrag = 2.4;

/// Exact linear-drag ballistic displacement: radial travel saturates with
/// `1 - exp(-k * t)` while gravity settles into a terminal-velocity parabola.
Offset _sparkOffset(
  double dirX,
  double dirY,
  double reach,
  double tau,
  double gravity,
) {
  if (tau <= 0.0) return Offset.zero;
  final settle = 1.0 - math.exp(-_kFwDrag * tau);
  final drop = gravity / _kFwDrag * (tau - settle / _kFwDrag);
  return Offset(dirX * reach * settle, dirY * reach * settle + drop);
}

// Seasonal firework pigments (explicit festive art direction for the
// New Year ambient layer; tuned separately for dark and light canvases).
const Color _kFwGoldDark = Color(0xFFFFD166);
const Color _kFwVermilionDark = Color(0xFFFF4D4F);
const Color _kFwCoralDark = Color(0xFFFF7A90);
const Color _kFwAmberDark = Color(0xFFFF9F1C);
const Color _kFwChampagneDark = Color(0xFFFFE3A3);
const Color _kFwIvoryDark = Color(0xFFFFF6E3);
const Color _kFwCrimsonLight = Color(0xFFD92D20);
const Color _kFwAmberLight = Color(0xFFD98A16);
const Color _kFwRoseLight = Color(0xFFE11D48);
const Color _kFwCopperLight = Color(0xFFEA580C);

const List<_FireworkPalette> _kFireworkPalettesDark = [
  // Champagne gold peony with vermilion chrysanthemum tips.
  _FireworkPalette(primary: _kFwGoldDark, secondary: _kFwVermilionDark, glitter: _kFwGoldDark),
  // Vermilion peony with gold tips.
  _FireworkPalette(primary: _kFwVermilionDark, secondary: _kFwGoldDark, glitter: _kFwAmberDark),
  // Ivory champagne willow with amber tips.
  _FireworkPalette(primary: _kFwChampagneDark, secondary: _kFwAmberDark, glitter: _kFwGoldDark),
  // Coral-pink peony with gold tips.
  _FireworkPalette(primary: _kFwCoralDark, secondary: _kFwGoldDark, glitter: _kFwIvoryDark),
];

const List<_FireworkPalette> _kFireworkPalettesLight = [
  _FireworkPalette(primary: _kFwAmberLight, secondary: _kFwCrimsonLight, glitter: _kFwAmberLight),
  _FireworkPalette(primary: _kFwCrimsonLight, secondary: _kFwAmberLight, glitter: _kFwCopperLight),
  _FireworkPalette(primary: _kFwCopperLight, secondary: _kFwRoseLight, glitter: _kFwAmberLight),
  _FireworkPalette(primary: _kFwRoseLight, secondary: _kFwAmberLight, glitter: _kFwCrimsonLight),
];

const List<_FireworkSpec> _kFireworks = [
  _FireworkSpec(fx: 0.12, fy: 0.13, launchFx: 0.14, period: 4.90, offset: 0.88, radius: 108, sparks: 34, palette: 0, seed: 11.3, wideOnly: false),
  _FireworkSpec(fx: 0.24, fy: 0.29, launchFx: 0.21, period: 5.75, offset: 0.50, radius: 92, sparks: 28, palette: 1, seed: 23.7, wideOnly: false),
  _FireworkSpec(fx: 0.42, fy: 0.11, launchFx: 0.39, period: 4.65, offset: 0.18, radius: 98, sparks: 30, palette: 2, seed: 37.1, wideOnly: false),
  _FireworkSpec(fx: 0.62, fy: 0.16, launchFx: 0.65, period: 5.40, offset: 0.32, radius: 114, sparks: 36, palette: 3, seed: 41.9, wideOnly: false),
  _FireworkSpec(fx: 0.78, fy: 0.33, launchFx: 0.81, period: 5.15, offset: 0.74, radius: 90, sparks: 26, palette: 1, seed: 53.3, wideOnly: false),
  _FireworkSpec(fx: 0.88, fy: 0.15, launchFx: 0.85, period: 4.80, offset: 0.62, radius: 104, sparks: 32, palette: 0, seed: 67.7, wideOnly: false),
  _FireworkSpec(fx: 0.16, fy: 0.42, launchFx: 0.12, period: 6.10, offset: 0.08, radius: 84, sparks: 24, palette: 3, seed: 79.1, wideOnly: false),
  _FireworkSpec(fx: 0.84, fy: 0.45, launchFx: 0.88, period: 6.35, offset: 0.44, radius: 86, sparks: 26, palette: 2, seed: 89.3, wideOnly: false),
];

const List<_HangingLanternSpec> _kHangingLanterns = [
  _HangingLanternSpec(fx: 0.055, cordLen: 46, scale: 1.06, phase: 0.3, freq: 0.58),
  _HangingLanternSpec(fx: 0.155, cordLen: 22, scale: 0.66, phase: 1.9, freq: 0.72),
  _HangingLanternSpec(fx: 0.835, cordLen: 26, scale: 0.74, phase: 3.4, freq: 0.64),
  _HangingLanternSpec(fx: 0.912, cordLen: 68, scale: 0.88, phase: 4.8, freq: 0.51),
  _HangingLanternSpec(fx: 0.962, cordLen: 36, scale: 1.16, phase: 2.5, freq: 0.46),
];

const List<_SkyLanternSpec> _kSkyLanterns = [
  _SkyLanternSpec(fx: 0.075, speed: 12.6, scale: 0.92, phase: 0.4, driftAmp: 22, driftFreq: 0.27, startOffset: 0.12),
  _SkyLanternSpec(fx: 0.195, speed: 17.8, scale: 0.68, phase: 2.1, driftAmp: 18, driftFreq: 0.33, startOffset: 0.61),
  _SkyLanternSpec(fx: 0.790, speed: 10.8, scale: 0.76, phase: 3.7, driftAmp: 20, driftFreq: 0.24, startOffset: 0.34),
  _SkyLanternSpec(fx: 0.895, speed: 21.4, scale: 1.02, phase: 5.1, driftAmp: 26, driftFreq: 0.31, startOffset: 0.82),
  _SkyLanternSpec(fx: 0.955, speed: 14.9, scale: 0.70, phase: 1.2, driftAmp: 16, driftFreq: 0.37, startOffset: 0.49),
];

const List<_EmberSpec> _kEmbers = [
  _EmberSpec(fx: 0.04, speed: 18, radius: 2.2, phase: 0.2, driftAmp: 12, driftFreq: 0.45, flickerFreq: 1.9, startOffset: 0.08),
  _EmberSpec(fx: 0.09, speed: 28, radius: 3.4, phase: 1.1, driftAmp: 16, driftFreq: 0.38, flickerFreq: 2.3, startOffset: 0.44),
  _EmberSpec(fx: 0.14, speed: 15, radius: 1.9, phase: 2.4, driftAmp: 10, driftFreq: 0.52, flickerFreq: 1.5, startOffset: 0.77),
  _EmberSpec(fx: 0.18, speed: 34, radius: 2.8, phase: 3.3, driftAmp: 19, driftFreq: 0.41, flickerFreq: 2.7, startOffset: 0.21),
  _EmberSpec(fx: 0.25, speed: 22, radius: 3.8, phase: 4.5, driftAmp: 14, driftFreq: 0.34, flickerFreq: 1.7, startOffset: 0.63),
  _EmberSpec(fx: 0.32, speed: 16, radius: 1.7, phase: 5.2, driftAmp: 9, driftFreq: 0.49, flickerFreq: 2.1, startOffset: 0.91),
  _EmberSpec(fx: 0.41, speed: 26, radius: 2.4, phase: 0.8, driftAmp: 13, driftFreq: 0.36, flickerFreq: 1.8, startOffset: 0.36),
  _EmberSpec(fx: 0.52, speed: 19, radius: 2.0, phase: 1.7, driftAmp: 11, driftFreq: 0.43, flickerFreq: 2.4, startOffset: 0.72),
  _EmberSpec(fx: 0.64, speed: 31, radius: 3.1, phase: 2.9, driftAmp: 15, driftFreq: 0.39, flickerFreq: 1.6, startOffset: 0.15),
  _EmberSpec(fx: 0.71, speed: 17, radius: 2.3, phase: 3.8, driftAmp: 12, driftFreq: 0.47, flickerFreq: 2.6, startOffset: 0.55),
  _EmberSpec(fx: 0.77, speed: 25, radius: 4.1, phase: 4.2, driftAmp: 18, driftFreq: 0.31, flickerFreq: 1.4, startOffset: 0.86),
  _EmberSpec(fx: 0.83, speed: 20, radius: 2.6, phase: 5.6, driftAmp: 14, driftFreq: 0.44, flickerFreq: 2.2, startOffset: 0.29),
  _EmberSpec(fx: 0.88, speed: 36, radius: 3.2, phase: 0.5, driftAmp: 20, driftFreq: 0.37, flickerFreq: 2.8, startOffset: 0.68),
  _EmberSpec(fx: 0.92, speed: 14, radius: 1.8, phase: 1.4, driftAmp: 10, driftFreq: 0.53, flickerFreq: 1.9, startOffset: 0.04),
  _EmberSpec(fx: 0.95, speed: 29, radius: 3.6, phase: 2.7, driftAmp: 17, driftFreq: 0.40, flickerFreq: 2.5, startOffset: 0.48),
  _EmberSpec(fx: 0.98, speed: 23, radius: 2.1, phase: 3.5, driftAmp: 11, driftFreq: 0.46, flickerFreq: 2.0, startOffset: 0.83),
];

class _AmbientMeshPainter extends CustomPainter {
  final double elapsedSec;
  final bool isDark;
  final Color baseBg;
  final Color blue;
  final Color indigo;
  final Color teal;
  final Color accent4;
  final bool showLanterns;
  final bool showEmbers;
  final bool showFireworks;
  final bool showSnow;
  final bool showPetals;
  final bool showStars;
  final bool showAurora;
  final bool showConfetti;
  final bool showBubbles;
  final bool animateEffects;
  final FeaturedFireworksConfig? fireworksConfig;
  final FeaturedParticlesConfig? particlesConfig;
  final Color crimsonBase;
  final Color amberBase;
  final Color accentBase;

  const _AmbientMeshPainter({
    required this.elapsedSec,
    required this.isDark,
    required this.baseBg,
    required this.blue,
    required this.indigo,
    required this.teal,
    required this.accent4,
    required this.showLanterns,
    required this.showEmbers,
    required this.showFireworks,
    required this.showSnow,
    required this.showPetals,
    required this.showStars,
    required this.showAurora,
    required this.showConfetti,
    required this.showBubbles,
    required this.animateEffects,
    required this.fireworksConfig,
    required this.particlesConfig,
    required this.crimsonBase,
    required this.amberBase,
    required this.accentBase,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    if (isDark) {
      final gradientColors = baseBg != IosColors.systemGroupedBgDark
          ? [baseBg, Color.lerp(baseBg, IosColors.ambientDarkEnd, 0.55)!]
          : const [IosColors.systemGroupedBgDark, IosColors.ambientDarkEnd];
      canvas.drawRect(
        rect,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: gradientColors,
          ).createShader(rect),
      );
    } else {
      canvas.drawRect(rect, Paint()..color = baseBg);
    }

    final longest = math.max(size.width, size.height);
    final dx1 = _organicWave(elapsedSec, 0.11, 0.2) * size.width * 0.06;
    final dy1 = _organicWave(elapsedSec, 0.095, 1.8) * size.height * 0.05;
    final dx2 = _organicWave(elapsedSec, 0.088, 3.1) * size.width * 0.07;
    final dy2 = _organicWave(elapsedSec, 0.104, 4.4) * size.height * 0.06;

    void drawBlob(Offset center, double radius, Color color, double alpha) {
      final shader = RadialGradient(
        colors: [
          color.withValues(alpha: alpha),
          color.withValues(alpha: alpha * 0.35),
          color.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.45, 1.0],
      ).createShader(Rect.fromCircle(center: center, radius: radius));
      canvas.drawCircle(center, radius, Paint()..shader = shader);
    }

    if (isDark) {
      drawBlob(
        Offset(size.width * 0.18 + dx1, size.height * 0.14 + dy1),
        longest * 0.56,
        blue,
        0.28,
      );
      drawBlob(
        Offset(size.width * 0.86 + dx2, size.height * 0.22 - dy1),
        longest * 0.52,
        indigo,
        0.22,
      );
      drawBlob(
        Offset(size.width * 0.26 - dx2, size.height * 0.84 + dy2),
        longest * 0.50,
        teal,
        0.14,
      );
      drawBlob(
        Offset(size.width * 0.80 - dx1, size.height * 0.78 - dy2),
        longest * 0.48,
        accent4,
        0.18,
      );
    } else {
      drawBlob(
        Offset(size.width * 0.16 + dx1, size.height * 0.12 + dy1),
        longest * 0.58,
        blue,
        0.22,
      );
      drawBlob(
        Offset(size.width * 0.86 + dx2, size.height * 0.20 - dy1),
        longest * 0.52,
        indigo,
        0.16,
      );
      drawBlob(
        Offset(size.width * 0.24 - dx2, size.height * 0.86 + dy2),
        longest * 0.52,
        teal,
        0.14,
      );
      drawBlob(
        Offset(size.width * 0.82 - dx1, size.height * 0.76 - dy2),
        longest * 0.42,
        accent4,
        0.08,
      );
    }

    final fxT = animateEffects ? elapsedSec * (particlesConfig?.speed ?? 1.0) : 0.0;
    if (showAurora) {
      _paintAurora(canvas, size, fxT, isDark);
    }
    if (showStars) {
      _paintStars(canvas, size, fxT, isDark);
    }
    if (showBubbles) {
      _paintBubbles(canvas, size, fxT, isDark);
    }
    if (showFireworks) {
      _paintNewYearFireworks(
        canvas,
        size,
        elapsedSec,
        isDark,
        fireworksConfig,
      );
    }
    if (showEmbers) {
      _paintSeasonalEmbers(canvas, size, elapsedSec, isDark);
    }
    if (showSnow) {
      _paintSnow(canvas, size, fxT, isDark);
    }
    if (showPetals) {
      _paintPetals(canvas, size, fxT, isDark);
    }
    if (showConfetti) {
      _paintConfetti(canvas, size, fxT, isDark);
    }
    if (showLanterns) {
      _paintNewYearLanterns(canvas, size, elapsedSec, isDark);
    }

    // Subtle deterministic anti-banding grain dots (very low opacity).
    final dotPaint = Paint()
      ..color = (isDark ? Colors.white : Colors.black).withValues(alpha: 0.018);
    final step = math.max(18.0, longest / 64.0);
    var seed = 1337;
    for (var y = 0.0; y < size.height; y += step) {
      for (var x = 0.0; x < size.width; x += step) {
        seed = (seed * 1664525 + 1013904223) & 0x7fffffff;
        final ox = ((seed % 100) / 100.0) * step;
        final oy = (((seed >> 7) % 100) / 100.0) * step;
        canvas.drawRect(Rect.fromLTWH(x + ox, y + oy, 1.2, 1.2), dotPaint);
      }
    }
  }

  List<_FireworkPalette> _resolveFireworkPalettes(
    FeaturedFireworksConfig? config, {
    required bool dark,
  }) {
    final raw = config?.colors;
    if (raw == null || raw.isEmpty) {
      return dark ? _kFireworkPalettesDark : _kFireworkPalettesLight;
    }
    Color tune(Color c) {
      final hsl = HSLColor.fromColor(c);
      if (dark) {
        return hsl.withLightness(hsl.lightness.clamp(0.58, 0.80)).toColor();
      }
      return hsl
          .withSaturation(math.max(hsl.saturation, 0.72))
          .withLightness(hsl.lightness.clamp(0.28, 0.46))
          .toColor();
    }

    final tuned = raw.map(tune).toList(growable: false);
    final len = tuned.length;
    return List<_FireworkPalette>.generate(len, (i) {
      return _FireworkPalette(
        primary: tuned[i],
        secondary: tuned[(i + 1) % len],
        glitter: tuned[(i + 2) % len],
      );
    }, growable: false);
  }

  /// New Year fireworks: independent launch slots across the upper sky
  /// band (clear of the central reading band), each cycling through
  /// ascent -> burst & bloom -> glitter fall & fade with per-cycle hashed
  /// variation so no two bursts ever look or time the same.
  void _paintNewYearFireworks(
    Canvas canvas,
    Size size,
    double t,
    bool dark,
    FeaturedFireworksConfig? config,
  ) {
    final viewportScale = (size.width / 1080.0).clamp(0.62, 1.06);
    final dot = math.max(0.85, viewportScale);
    final compact = size.width < 600.0;
    final activeSlots = (config?.maxConcurrent ?? _kFireworks.length)
        .clamp(2, _kFireworks.length);
    final periodScale = ((config?.burstPeriodSec ?? 4.4) / 4.4).clamp(0.5, 2.5);
    final baseOpacity = dark ? 0.72 : 0.56;
    final configuredOpacity = dark
        ? (config?.opacityDark ?? baseOpacity)
        : (config?.opacityLight ?? baseOpacity);
    final opacityFactor = (configuredOpacity / baseOpacity).clamp(0.35, 1.5);
    final palettes = _resolveFireworkPalettes(config, dark: dark);
    final blend = dark ? BlendMode.plus : BlendMode.srcOver;
    final gravity = 34.0 * viewportScale;
    final rise = (size.height * 0.20).clamp(110.0, 260.0);
    final trailColor = dark ? _kFwAmberDark : _kFwAmberLight;

    final fillPaint = Paint()..blendMode = blend;
    final strokePaint = Paint()
      ..blendMode = blend
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round;

    // Soft luminous spark heads using circles (visible across CanvasKit, Impeller, and Skia).
    void drawSparkPoints(
      List<Offset> pts,
      Color halo,
      Color core,
      double alpha,
      double diameter,
    ) {
      if (pts.isEmpty || alpha <= 0.004) return;
      final rHalo = math.max(2.6, diameter * 2.1);
      final rCore = math.max(1.2, diameter * 0.78);
      final haloPaint = Paint()
        ..blendMode = blend
        ..color = halo.withValues(
          alpha: (alpha * (dark ? 0.45 : 0.36) * opacityFactor).clamp(0.0, 1.0),
        );
      final corePaint = Paint()
        ..blendMode = blend
        ..color = core.withValues(
          alpha: (alpha * (dark ? 0.92 : 0.86) * opacityFactor).clamp(0.0, 1.0),
        );
      for (final pt in pts) {
        canvas.drawCircle(pt, rHalo, haloPaint);
        canvas.drawCircle(pt, rCore, corePaint);
      }
    }

    for (var idx = 0; idx < activeSlots; idx++) {
      final spec = _kFireworks[idx];
      if (compact && spec.wideOnly) continue;

      final effectivePeriod = spec.period * periodScale;
      final cyclePos = t / effectivePeriod + spec.offset;
      final cycle = cyclePos.floor();
      final u = cyclePos - cycle;

      final h0 = _hash01(cycle, spec.seed);
      final h1 = _hash01(cycle, spec.seed + 1.91);
      final h2 = _hash01(cycle, spec.seed + 3.17);
      final h3 = _hash01(cycle, spec.seed + 5.43);
      final h4 = _hash01(cycle, spec.seed + 8.29);

      final burst = Offset(
        (spec.fx + (h0 - 0.5) * 0.05) * size.width,
        (spec.fy + (h1 - 0.5) * 0.06) * size.height,
      );
      final reach = spec.radius * viewportScale * (0.84 + h2 * 0.32);
      final palette = palettes[
          (spec.palette + (h3 * palettes.length).floor()) % palettes.length];
      final hot = dark
          ? Color.lerp(palette.primary, _kFwIvoryDark, 0.45)!
          : palette.primary;

      // Phase 1: Ascent -- glowing comet head on a gently curved path.
      if (u < _kFwAscentEnd) {
        final launch = Offset(
          (spec.launchFx + (h2 - 0.5) * 0.04) * size.width,
          burst.dy + rise * (0.86 + h1 * 0.28),
        );
        final bend = (h4 - 0.5) * 52.0 * viewportScale;

        Offset shellAt(double a) {
          final e = 1.0 - (1.0 - a) * (1.0 - a);
          return Offset(
            launch.dx + (burst.dx - launch.dx) * e + math.sin(math.pi * e) * bend,
            launch.dy + (burst.dy - launch.dy) * e,
          );
        }

        final a = u / _kFwAscentEnd;
        final fadeIn = (a / 0.28).clamp(0.0, 1.0);
        final head = shellAt(a);

        // Fading gold/amber spark trail.
        for (var k = 1; k <= 8; k++) {
          final ta = a - k * 0.032;
          if (ta <= 0.0) break;
          final jitter = math.sin(t * 17.0 + k * 2.3 + spec.seed) * 1.6 * dot;
          final pt = shellAt(ta) + Offset(jitter, k * 0.6 * dot);
          final flick = 0.6 + 0.4 * math.sin(t * 23.0 + k * 1.7 + spec.seed);
          final fade = 1.0 - k / 9.0;
          fillPaint.color = trailColor.withValues(
            alpha: ((dark ? 0.62 : 0.48) *
                    fade *
                    fade *
                    flick *
                    fadeIn *
                    opacityFactor)
                .clamp(0.0, 1.0),
          );
          canvas.drawCircle(pt, math.max(0.6, (1.9 - k * 0.15) * dot), fillPaint);
        }

        // Concentric soft comet head glow.
        final pulse = 0.85 + 0.15 * math.sin(t * 31.0 + spec.seed);
        fillPaint.color = palette.primary.withValues(
          alpha: ((dark ? 0.16 : 0.12) * fadeIn * opacityFactor).clamp(0.0, 1.0),
        );
        canvas.drawCircle(head, 9.0 * dot * pulse, fillPaint);
        fillPaint.color = trailColor.withValues(
          alpha: ((dark ? 0.34 : 0.28) * fadeIn * opacityFactor).clamp(0.0, 1.0),
        );
        canvas.drawCircle(head, 4.6 * dot * pulse, fillPaint);
        fillPaint.color = (dark ? _kFwIvoryDark : palette.primary).withValues(
          alpha: ((dark ? 0.96 : 0.86) * fadeIn * opacityFactor).clamp(0.0, 1.0),
        );
        canvas.drawCircle(head, 2.1 * dot, fillPaint);
        continue;
      }

      final tau = (u - _kFwAscentEnd) * effectivePeriod;
      final inBloom = u < _kFwBloomEnd;
      final bloomT = inBloom
          ? (u - _kFwAscentEnd) / (_kFwBloomEnd - _kFwAscentEnd)
          : 1.0;
      final glitterT = inBloom ? 0.0 : (u - _kFwBloomEnd) / (1.0 - _kFwBloomEnd);
      final fall = 1.0 - glitterT;

      // Phase 2a: Central soft radial flash bloom + warm sky illumination.
      final flash = math.exp(-tau * 4.2);
      final skyGlow = math.exp(-tau * 1.3);
      if (skyGlow > 0.02) {
        final glowR = reach * (1.25 + 0.65 * (1.0 - math.exp(-tau * 5.0)));
        final flashCore = dark
            ? _kFwIvoryDark
            : Color.lerp(palette.primary, Colors.white, 0.45)!;
        final coreA = (dark ? 0.84 : 0.52) * opacityFactor;
        final glowA = (dark ? 0.15 : 0.11) * opacityFactor;
        final glowShader = RadialGradient(
          colors: [
            flashCore.withValues(
              alpha: (flash * coreA + skyGlow * glowA).clamp(0.0, 1.0),
            ),
            palette.primary.withValues(
              alpha: (flash * coreA * 0.45 + skyGlow * glowA * 0.8)
                  .clamp(0.0, 1.0),
            ),
            palette.primary.withValues(
              alpha: (skyGlow * glowA * 0.35).clamp(0.0, 1.0),
            ),
            palette.primary.withValues(alpha: 0.0),
          ],
          stops: const [0.0, 0.16, 0.48, 1.0],
        ).createShader(Rect.fromCircle(center: burst, radius: glowR));
        canvas.drawCircle(
          burst,
          glowR,
          Paint()
            ..blendMode = blend
            ..shader = glowShader,
        );
      }

      // Phase 2b / 3: Primary radial sparks with drag + gravity, dissolving
      // into twinkling falling glitter.
      final sparkCount =
          math.min(36, math.max(24, spec.sparks + (h0 * 7.0).floor() - 3));
      final rotation = h4 * _kTwoPi;
      final tailLag = inBloom
          ? 0.34 * (1.0 - 0.6 * bloomT)
          : 0.136 * math.pow(fall, 1.2).toDouble();
      final tailAlpha = inBloom ? 1.0 - 0.5 * bloomT : 0.5 * fall * fall;
      final headAlpha = inBloom
          ? 1.0 - 0.35 * bloomT
          : 0.65 * math.pow(fall, 1.5).toDouble();
      final twinkleDepth = inBloom ? 0.0 : (glitterT / 0.25).clamp(0.0, 1.0);
      final headSize =
          (inBloom ? 3.0 - 1.2 * bloomT : 1.8 - 0.6 * glitterT) * dot;

      final outerTail = Path();
      final innerTail = Path();
      final litHeads = <Offset>[];
      final dimHeads = <Offset>[];

      for (var i = 0; i < sparkCount; i++) {
        final hs = _hash01(i + cycle * 97, spec.seed + 2.71);
        final angle = rotation + i * _kTwoPi / sparkCount + (hs - 0.5) * 0.16;
        final dirX = math.cos(angle);
        final dirY = math.sin(angle);
        final r = reach * (0.86 + 0.22 * _hash01(i + cycle * 97, spec.seed + 4.13));

        final headPt = burst + _sparkOffset(dirX, dirY, r, tau, gravity);
        final midPt =
            burst + _sparkOffset(dirX, dirY, r, tau - tailLag * 0.5, gravity);
        final tailPt =
            burst + _sparkOffset(dirX, dirY, r, tau - tailLag, gravity);

        // Quadratic through the mid sample to follow the falling arc.
        final ctrl = midPt * 2.0 - (tailPt + headPt) * 0.5;
        outerTail
          ..moveTo(tailPt.dx, tailPt.dy)
          ..quadraticBezierTo(ctrl.dx, ctrl.dy, headPt.dx, headPt.dy);
        innerTail
          ..moveTo(midPt.dx, midPt.dy)
          ..lineTo(headPt.dx, headPt.dy);

        final flicker = math.sin(t * (9.0 + hs * 8.0) + hs * 20.0);
        if (twinkleDepth == 0.0 || flicker > 0.0) {
          litHeads.add(headPt);
        } else {
          dimHeads.add(headPt);
        }

        // Delicate falling glitter drips shed from every other spark.
        if (!inBloom && i.isEven) {
          final drip = headPt +
              Offset(
                (hs - 0.5) * 4.0 * dot,
                glitterT * glitterT * 26.0 * dot * (0.6 + hs * 0.8),
              );
          if (flicker > 0.3) {
            dimHeads.add(drip);
          } else {
            litHeads.add(drip);
          }
        }
      }

      if (tailAlpha > 0.004) {
        strokePaint
          ..color = palette.primary.withValues(
            alpha: (tailAlpha * (dark ? 0.52 : 0.46) * opacityFactor)
                .clamp(0.0, 1.0),
          )
          ..strokeWidth = 3.4 * dot;
        canvas.drawPath(outerTail, strokePaint);
        strokePaint
          ..color = hot.withValues(
            alpha: (tailAlpha * (dark ? 0.90 : 0.80) * opacityFactor)
                .clamp(0.0, 1.0),
          )
          ..strokeWidth = 1.65 * dot;
        canvas.drawPath(innerTail, strokePaint);
      }

      final headCore = Color.lerp(hot, palette.glitter, twinkleDepth)!;
      drawSparkPoints(litHeads, palette.primary, headCore, headAlpha, headSize);
      drawSparkPoints(
        dimHeads,
        palette.primary,
        headCore,
        headAlpha * (1.0 - 0.78 * twinkleDepth),
        headSize * 0.85,
      );

      // Phase 2c: Inner chrysanthemum ring with crackling secondary tips.
      final ringTau = tau - 0.07;
      if (inBloom && ringTau > 0.0) {
        final ringCount = sparkCount ~/ 2;
        final ringFade = math.pow(1.0 - bloomT, 0.7).toDouble();
        final ringReach = reach * 0.5;
        final ringRotation = rotation + math.pi / sparkCount;
        final crackle = ((bloomT - 0.35) / 0.3).clamp(0.0, 1.0);
        final ringTail = Path();
        final ringLit = <Offset>[];
        final ringDim = <Offset>[];

        for (var j = 0; j < ringCount; j++) {
          final hs = _hash01(j + cycle * 61, spec.seed + 6.07);
          final angle = ringRotation + j * _kTwoPi / ringCount;
          final dirX = math.cos(angle);
          final dirY = math.sin(angle);
          final r = ringReach * (0.9 + 0.2 * hs);
          final headPt =
              burst + _sparkOffset(dirX, dirY, r, ringTau, gravity * 0.8);
          final tailPt =
              burst + _sparkOffset(dirX, dirY, r, ringTau - 0.16, gravity * 0.8);
          ringTail
            ..moveTo(tailPt.dx, tailPt.dy)
            ..lineTo(headPt.dx, headPt.dy);

          final flick = math.sin(t * (13.0 + hs * 9.0) + hs * 31.0);
          if (crackle > 0.0 && flick < -0.2) {
            ringDim.add(headPt);
          } else {
            ringLit.add(headPt);
          }
        }

        strokePaint
          ..color = palette.secondary.withValues(
            alpha: (ringFade * (dark ? 0.55 : 0.42) * opacityFactor)
                .clamp(0.0, 1.0),
          )
          ..strokeWidth = 1.2 * dot;
        canvas.drawPath(ringTail, strokePaint);

        final tipCore = dark
            ? Color.lerp(palette.secondary, _kFwIvoryDark, 0.3)!
            : palette.secondary;
        drawSparkPoints(
          ringLit,
          palette.secondary,
          tipCore,
          (ringFade * (1.0 + crackle * 0.3)).clamp(0.0, 1.0),
          2.2 * dot,
        );
        drawSparkPoints(
          ringDim,
          palette.secondary,
          tipCore,
          ringFade * (1.0 - 0.8 * crackle),
          1.7 * dot,
        );
      }
    }
  }

  /// 16 floating golden bokeh embers.
  void _paintSeasonalEmbers(
    Canvas canvas,
    Size size,
    double t,
    bool dark,
  ) {
    final warmCore = Color.lerp(amberBase, Colors.white, dark ? 0.68 : 0.76)!;
    final warmGold = Color.lerp(amberBase, Colors.white, dark ? 0.26 : 0.34)!;

    for (final ember in _kEmbers) {
      final span = size.height + 60.0;
      final rawY = (ember.startOffset * span + t * ember.speed) % span;
      final y = size.height + 30.0 - rawY;
      final drift = _organicWave(t, ember.driftFreq, ember.phase) * ember.driftAmp;
      final x = ember.fx * size.width + drift;
      final flicker = _organicGlow(t, ember.flickerFreq, ember.phase + 0.7);
      final r = ember.radius * (0.78 + flicker * 0.36);
      final alpha = dark
          ? (0.28 + flicker * 0.44)
          : (0.16 + flicker * 0.28);

      final haloShader = RadialGradient(
        colors: [
          warmCore.withValues(alpha: alpha),
          warmGold.withValues(alpha: alpha * 0.45),
          warmGold.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(x, y), radius: r * 3.2));
      canvas.drawCircle(
        Offset(x, y),
        r * 3.2,
        Paint()..shader = haloShader,
      );
      canvas.drawCircle(
        Offset(x, y),
        r * 0.55,
        Paint()..color = warmCore.withValues(alpha: (alpha * 1.15).clamp(0.0, 0.92)),
      );
    }
  }

  void _paintNewYearLanterns(
    Canvas canvas,
    Size size,
    double t,
    bool dark,
  ) {
    final warmCore = Color.lerp(amberBase, Colors.white, dark ? 0.68 : 0.76)!;
    final warmGold = Color.lerp(amberBase, Colors.white, dark ? 0.26 : 0.34)!;
    final silkEdge = Color.lerp(accentBase, crimsonBase, 0.55)!;
    final deepCrimson = Color.lerp(crimsonBase, Colors.black, dark ? 0.22 : 0.14)!;
    final capGoldLight = Color.lerp(amberBase, Colors.white, 0.48)!;
    final capGoldDark = Color.lerp(amberBase, deepCrimson, 0.38)!;

    final viewportScale = (size.width / 1080.0).clamp(0.62, 1.06);

    // 1. 5 rising translucent glowing sky lanterns (孔明灯)
    for (final spec in _kSkyLanterns) {
      final span = size.height + 160.0;
      final rawY = (spec.startOffset * span + t * spec.speed) % span;
      final cy = size.height + 80.0 - rawY;

      double xAt(double time) =>
          spec.fx * size.width +
          _organicWave(time, spec.driftFreq, spec.phase) * spec.driftAmp;

      final cx = xAt(t);
      final dxDt = (xAt(t + 0.05) - xAt(t - 0.05)) / 0.10;
      final tilt = (dxDt * 0.011).clamp(-0.22, 0.22);
      final glowPulse = _organicGlow(t, spec.driftFreq * 3.2, spec.phase + 1.4);
      final s = spec.scale * viewportScale;
      final w = 30.0 * s;
      final h = 38.0 * s;

      // Soft vertical fade near top/bottom edges
      final edgeFade = ((cy + 50.0) / 110.0).clamp(0.0, 1.0) *
          ((size.height + 50.0 - cy) / 110.0).clamp(0.0, 1.0);
      final intensity = (0.72 + glowPulse * 0.28) * edgeFade;
      if (intensity <= 0.01) continue;

      canvas.save();
      canvas.translate(cx, cy);
      canvas.rotate(tilt);

      // Multi-stop radial ambient halo
      final haloR = math.max(w, h) * 2.1;
      final haloAlpha = (dark ? 0.26 : 0.13) * intensity;
      final haloShader = RadialGradient(
        colors: [
          warmGold.withValues(alpha: haloAlpha),
          silkEdge.withValues(alpha: haloAlpha * 0.42),
          silkEdge.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.45, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(0, h * 0.08), radius: haloR));
      canvas.drawCircle(Offset(0, h * 0.08), haloR, Paint()..shader = haloShader);

      // Translucent lantern dome shape
      final bodyPath = Path()
        ..moveTo(-w * 0.30, h * 0.48)
        ..cubicTo(-w * 0.56, h * 0.12, -w * 0.62, -h * 0.30, -w * 0.28, -h * 0.48)
        ..quadraticBezierTo(0, -h * 0.56, w * 0.28, -h * 0.48)
        ..cubicTo(w * 0.62, -h * 0.30, w * 0.56, h * 0.12, w * 0.30, h * 0.48)
        ..close();

      final bodyAlpha = (dark ? 0.72 : 0.48) * intensity;
      final bodyRect = Rect.fromCenter(center: Offset.zero, width: w * 1.25, height: h * 1.15);
      final bodyShader = RadialGradient(
        center: const Alignment(0.0, 0.42),
        radius: 0.95,
        colors: [
          warmCore.withValues(alpha: (bodyAlpha * 1.08).clamp(0.0, 0.95)),
          warmGold.withValues(alpha: bodyAlpha * 0.92),
          silkEdge.withValues(alpha: bodyAlpha * 0.62),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(bodyRect);
      canvas.drawPath(bodyPath, Paint()..shader = bodyShader);

      // Delicate silk outline + inner curved rib
      final ribPaint = Paint()
        ..color = warmCore.withValues(alpha: (dark ? 0.24 : 0.18) * intensity)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 0.7 * s;
      canvas.drawPath(bodyPath, ribPaint);
      canvas.drawLine(
        Offset(0, -h * 0.50),
        Offset(0, h * 0.46),
        ribPaint..color = warmGold.withValues(alpha: (dark ? 0.18 : 0.14) * intensity),
      );

      // Glowing candle base aperture
      canvas.drawOval(
        Rect.fromCenter(center: Offset(0, h * 0.47), width: w * 0.58, height: 5.5 * s),
        Paint()
          ..color = warmCore.withValues(alpha: (dark ? 0.78 : 0.52) * intensity),
      );
      canvas.drawCircle(
        Offset(0, h * 0.38),
        4.2 * s * (0.85 + glowPulse * 0.25),
        Paint()..color = warmCore.withValues(alpha: (dark ? 0.90 : 0.62) * intensity),
      );

      canvas.restore();
    }

    // 2. 5 hanging glowing translucent palace lanterns
    for (final spec in _kHangingLanterns) {
      final anchorX = spec.fx * size.width;
      final s = spec.scale * viewportScale;
      final cordLen = spec.cordLen * viewportScale;
      final rx = 25.0 * s;
      final ry = 20.0 * s;
      final sway = _organicWave(t, spec.freq, spec.phase) * 0.095;
      final tasselLag =
          _organicWave(t - 0.35, spec.freq * 1.18, spec.phase + 0.45) * 0.19 -
              sway * 0.45;
      final glowPulse = _organicGlow(t, spec.freq * 1.45, spec.phase + 1.1);

      canvas.save();
      canvas.translate(anchorX, -4.0);
      canvas.rotate(sway);

      // Thin gilded hanging cord
      canvas.drawLine(
        Offset.zero,
        Offset(0, cordLen),
        Paint()
          ..color = capGoldLight.withValues(alpha: dark ? 0.62 : 0.48)
          ..strokeWidth = 1.2 * s
          ..strokeCap = StrokeCap.round,
      );

      final centerY = cordLen + ry + 3.5 * s;

      // Multi-stop radial glow halo
      final haloR = rx * (2.65 + glowPulse * 0.35);
      final haloAlpha = (dark ? 0.30 : 0.15) * (0.76 + glowPulse * 0.24);
      final haloShader = RadialGradient(
        colors: [
          warmGold.withValues(alpha: haloAlpha),
          silkEdge.withValues(alpha: haloAlpha * 0.45),
          silkEdge.withValues(alpha: 0.0),
        ],
        stops: const [0.0, 0.42, 1.0],
      ).createShader(Rect.fromCircle(center: Offset(0, centerY), radius: haloR));
      canvas.drawCircle(Offset(0, centerY), haloR, Paint()..shader = haloShader);

      final bodyRect = Rect.fromCenter(
        center: Offset(0, centerY),
        width: rx * 2,
        height: ry * 2,
      );

      // Translucent silk-glass oblate body
      final bodyAlpha = (dark ? 0.80 : 0.56) * (0.86 + glowPulse * 0.14);
      final bodyShader = RadialGradient(
        center: const Alignment(0.0, -0.06),
        radius: 0.92,
        colors: [
          warmCore.withValues(alpha: (bodyAlpha * 1.06).clamp(0.0, 0.96)),
          warmGold.withValues(alpha: bodyAlpha * 0.88),
          silkEdge.withValues(alpha: bodyAlpha * 0.84),
          deepCrimson.withValues(alpha: bodyAlpha * 0.72),
        ],
        stops: const [0.0, 0.34, 0.74, 1.0],
      ).createShader(bodyRect);
      canvas.drawOval(bodyRect, Paint()..shader = bodyShader);

      // Delicate curved vertical ribs
      final ribPaint = Paint()
        ..color = capGoldLight.withValues(alpha: dark ? 0.28 : 0.20)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 0.75 * s;
      for (final factor in const [-0.66, -0.34, 0.0, 0.34, 0.66]) {
        if (factor == 0.0) {
          canvas.drawLine(
            Offset(0, centerY - ry + 1.5 * s),
            Offset(0, centerY + ry - 1.5 * s),
            ribPaint,
          );
        } else {
          final ribRect = Rect.fromCenter(
            center: Offset(0, centerY),
            width: rx * 2 * factor.abs(),
            height: ry * 2 * 0.98,
          );
          canvas.drawArc(
            ribRect,
            factor < 0 ? math.pi * 0.5 : -math.pi * 0.5,
            math.pi,
            false,
            ribPaint,
          );
        }
      }

      // Subtle top-left glass specular highlight
      canvas.save();
      canvas.translate(-rx * 0.38, centerY - ry * 0.34);
      canvas.rotate(-0.55);
      canvas.drawOval(
        Rect.fromCenter(center: Offset.zero, width: rx * 0.44, height: ry * 0.20),
        Paint()..color = Colors.white.withValues(alpha: dark ? 0.24 : 0.36),
      );
      canvas.restore();

      // Rim outline
      canvas.drawOval(
        bodyRect,
        Paint()
          ..color = warmGold.withValues(alpha: dark ? 0.34 : 0.24)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 0.8 * s,
      );

      // Gilded top & bottom caps
      final capW = rx * 0.76;
      final capH = 5.2 * s;
      final capShader = LinearGradient(
        begin: Alignment.centerLeft,
        end: Alignment.centerRight,
        colors: [capGoldDark, capGoldLight, capGoldDark],
        stops: const [0.0, 0.5, 1.0],
      ).createShader(Rect.fromCenter(center: Offset(0, centerY), width: capW, height: capH));
      final capPaint = Paint()..shader = capShader;
      final topCap = RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(0, centerY - ry + 0.5 * s), width: capW, height: capH),
        Radius.circular(2.0 * s),
      );
      final bottomCap = RRect.fromRectAndRadius(
        Rect.fromCenter(center: Offset(0, centerY + ry - 0.5 * s), width: capW, height: capH),
        Radius.circular(2.0 * s),
      );
      canvas.drawRRect(topCap, capPaint);
      canvas.drawRRect(bottomCap, capPaint);

      // Phase-lagged multi-strand swaying tassels
      canvas.save();
      canvas.translate(0, centerY + ry + capH * 0.45);
      canvas.rotate(tasselLag);

      // Knot bead
      canvas.drawCircle(
        Offset(0, 2.2 * s),
        2.6 * s,
        Paint()..color = capGoldLight.withValues(alpha: dark ? 0.88 : 0.70),
      );

      final tasselLen = 24.0 * s;
      for (var i = -2; i <= 2; i++) {
        final strandPhase = spec.phase + i * 0.28;
        final tipDrift =
            _organicWave(t - 0.42 - i.abs() * 0.06, spec.freq * 1.4, strandPhase) *
                2.6 *
                s;
        final startX = i * 1.6 * s;
        final endX = i * 2.5 * s + tipDrift;
        final strandPath = Path()
          ..moveTo(startX, 3.8 * s)
          ..quadraticBezierTo(
            (startX + endX) * 0.5,
            tasselLen * 0.55,
            endX,
            tasselLen - i.abs() * 1.4 * s,
          );
        canvas.drawPath(
          strandPath,
          Paint()
            ..color = (i.isEven ? silkEdge : capGoldLight)
                .withValues(alpha: dark ? 0.72 : 0.50)
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1.15 * s
            ..strokeCap = StrokeCap.round,
        );
      }

      canvas.restore();
      canvas.restore();
    }
  }

  List<Color> _resolveParticleColors(List<Color> fallback) {
    final custom = particlesConfig?.colors;
    if (custom != null && custom.isNotEmpty) return custom;
    return fallback;
  }

  double _particleOpacityScale(bool dark) {
    final base = dark ? 0.78 : 0.65;
    final configured = dark
        ? (particlesConfig?.opacityDark ?? base)
        : (particlesConfig?.opacityLight ?? base);
    return (configured / base).clamp(0.2, 1.5);
  }

  void _paintAurora(Canvas canvas, Size size, double t, bool dark) {
    final colors = _resolveParticleColors([blue, teal, indigo]);
    final scale = _particleOpacityScale(dark);
    final bandCount = 3;
    for (var b = 0; b < bandCount; b++) {
      final c = colors[b % colors.length];
      final phase = b * 2.1 + 0.4;
      final baseY = size.height * (0.14 + b * 0.10);
      final amp = size.height * (0.045 + b * 0.012);
      final thickness = size.height * (0.13 + b * 0.025);
      final path = Path()..moveTo(-20.0, baseY);
      const segs = 12;
      for (var i = 0; i <= segs; i++) {
        final fx = i / segs;
        final x = fx * (size.width + 40.0) - 20.0;
        final wave = math.sin(fx * _kTwoPi * 0.9 + t * (0.28 + b * 0.06) + phase) * amp +
            math.sin(fx * _kTwoPi * 1.7 - t * 0.19 + phase * 1.3) * (amp * 0.45);
        path.lineTo(x, baseY + wave);
      }
      for (var i = segs; i >= 0; i--) {
        final fx = i / segs;
        final x = fx * (size.width + 40.0) - 20.0;
        final wave = math.sin(fx * _kTwoPi * 0.9 + t * (0.28 + b * 0.06) + phase) * amp +
            math.sin(fx * _kTwoPi * 1.7 - t * 0.19 + phase * 1.3) * (amp * 0.45);
        path.lineTo(x, baseY + wave + thickness);
      }
      path.close();

      final alpha = ((dark ? 0.22 : 0.14) * scale).clamp(0.0, 0.55);
      final rect = Rect.fromLTWH(0, math.max(0, baseY - amp), size.width, thickness + amp * 2);
      canvas.drawPath(
        path,
        Paint()
          ..blendMode = dark ? BlendMode.plus : BlendMode.srcOver
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [
              c.withValues(alpha: 0.0),
              c.withValues(alpha: alpha),
              c.withValues(alpha: alpha * 0.55),
              c.withValues(alpha: 0.0),
            ],
            stops: const [0.0, 0.35, 0.68, 1.0],
          ).createShader(rect),
      );
    }
  }

  void _paintStars(Canvas canvas, Size size, double t, bool dark) {
    final scale = _particleOpacityScale(dark);
    final colors = _resolveParticleColors([
      dark ? Colors.white : indigo,
      amberBase,
      teal,
    ]);
    for (var i = 0; i < 26; i++) {
      final hx = _hash01(i, 3.17);
      final hy = _hash01(i, 7.41);
      final hs = _hash01(i, 11.9);
      final x = hx * size.width;
      final y = hy * size.height * 0.62;
      final twinkle = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * (1.2 + hs * 1.8) + i * 1.7));
      final r = (1.1 + hs * 2.0) * (0.85 + twinkle * 0.25);
      final alpha = ((dark ? 0.68 : 0.36) * twinkle * scale).clamp(0.0, 0.95);
      final col = colors[i % colors.length];
      canvas.drawCircle(
        Offset(x, y),
        r * 2.8,
        Paint()
          ..shader = RadialGradient(
            colors: [
              col.withValues(alpha: alpha * 0.55),
              col.withValues(alpha: 0.0),
            ],
          ).createShader(Rect.fromCircle(center: Offset(x, y), radius: r * 2.8)),
      );
      canvas.drawCircle(
        Offset(x, y),
        r * 0.72,
        Paint()..color = (dark ? Colors.white : col).withValues(alpha: alpha),
      );
      if (i % 5 == 0) {
        final arm = r * 3.6 * twinkle;
        final glintPaint = Paint()
          ..color = (dark ? Colors.white : col).withValues(alpha: alpha * 0.72)
          ..strokeWidth = 0.9
          ..strokeCap = StrokeCap.round;
        canvas.drawLine(Offset(x - arm, y), Offset(x + arm, y), glintPaint);
        canvas.drawLine(Offset(x, y - arm), Offset(x, y + arm), glintPaint);
      }
    }
  }

  void _paintSnow(Canvas canvas, Size size, double t, bool dark) {
    final scale = _particleOpacityScale(dark);
    final colors = _resolveParticleColors([
      dark ? Colors.white : blue,
    ]);
    final span = size.height + 40.0;
    for (var i = 0; i < 24; i++) {
      final hx = _hash01(i, 5.21);
      final hy = _hash01(i, 9.83);
      final hs = _hash01(i, 13.7);
      final speed = 18.0 + hs * 26.0;
      final y = ((hy * span + t * speed) % span) - 20.0;
      final sway = math.sin(t * (0.45 + hs * 0.45) + i * 1.9) * (10.0 + hs * 14.0);
      final x = (hx * size.width + sway + size.width) % size.width;
      final r = 1.8 + hs * 3.6;
      final alpha = ((dark ? 0.58 : 0.40) * (0.55 + hs * 0.45) * scale).clamp(0.0, 0.92);
      final col = colors[i % colors.length];
      canvas.drawCircle(
        Offset(x, y),
        r * 2.1,
        Paint()
          ..shader = RadialGradient(
            colors: [
              col.withValues(alpha: alpha * 0.52),
              col.withValues(alpha: 0.0),
            ],
          ).createShader(Rect.fromCircle(center: Offset(x, y), radius: r * 2.1)),
      );
      canvas.drawCircle(
        Offset(x, y),
        r * 0.65,
        Paint()..color = col.withValues(alpha: alpha),
      );
    }
  }

  void _paintPetals(Canvas canvas, Size size, double t, bool dark) {
    final scale = _particleOpacityScale(dark);
    final colors = _resolveParticleColors([blue, accent4, indigo]);
    final spanY = size.height + 60.0;
    final spanX = size.width + 60.0;
    for (var i = 0; i < 18; i++) {
      final hx = _hash01(i, 4.13);
      final hy = _hash01(i, 8.27);
      final hs = _hash01(i, 15.1);
      final speedY = 20.0 + hs * 22.0;
      final driftX = 8.0 + hs * 14.0;
      final y = ((hy * spanY + t * speedY) % spanY) - 30.0;
      final sway = math.sin(t * (0.55 + hs * 0.5) + i * 2.3) * 20.0;
      final x = ((hx * spanX + t * driftX + sway) % spanX) - 30.0;
      final rot = t * (0.45 + hs * 0.7) * (i.isEven ? 1.0 : -1.0) + i * 0.9;
      final w = 9.0 + hs * 8.0;
      final h = 5.0 + hs * 4.5;
      final alpha = ((dark ? 0.56 : 0.42) * scale).clamp(0.0, 0.88);
      final col = colors[i % colors.length];

      canvas.save();
      canvas.translate(x, y);
      canvas.rotate(rot);
      final rect = Rect.fromCenter(center: Offset.zero, width: w, height: h);
      canvas.drawOval(
        rect,
        Paint()
          ..shader = RadialGradient(
            center: const Alignment(-0.25, -0.25),
            radius: 0.9,
            colors: [
              Color.lerp(col, Colors.white, dark ? 0.42 : 0.55)!
                  .withValues(alpha: alpha),
              col.withValues(alpha: alpha * 0.82),
            ],
          ).createShader(rect),
      );
      canvas.restore();
    }
  }

  void _paintConfetti(Canvas canvas, Size size, double t, bool dark) {
    final scale = _particleOpacityScale(dark);
    final colors = _resolveParticleColors([blue, indigo, teal, accent4, amberBase]);
    final spanY = size.height + 50.0;
    for (var i = 0; i < 22; i++) {
      final hx = _hash01(i, 6.19);
      final hy = _hash01(i, 12.3);
      final hs = _hash01(i, 17.5);
      final speed = 24.0 + hs * 28.0;
      final y = ((hy * spanY + t * speed) % spanY) - 25.0;
      final sway = math.sin(t * (0.65 + hs * 0.55) + i * 2.1) * 18.0;
      final x = (hx * size.width + sway + size.width) % size.width;
      final rot = t * (0.9 + hs * 1.1) * (i.isEven ? 1.0 : -1.0) + i;
      final tilt = math.cos(t * (1.6 + hs * 1.2) + i * 1.3);
      final w = 7.0 + hs * 5.0;
      final h = math.max(1.8, (3.2 + hs * 2.4) * tilt.abs());
      final alpha = ((dark ? 0.62 : 0.48) * scale).clamp(0.0, 0.90);
      final col = colors[i % colors.length];

      canvas.save();
      canvas.translate(x, y);
      canvas.rotate(rot);
      canvas.drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromCenter(center: Offset.zero, width: w, height: h),
          const Radius.circular(1.5),
        ),
        Paint()..color = col.withValues(alpha: alpha),
      );
      canvas.restore();
    }
  }

  void _paintBubbles(Canvas canvas, Size size, double t, bool dark) {
    final scale = _particleOpacityScale(dark);
    final colors = _resolveParticleColors([blue, teal, indigo]);
    final spanY = size.height + 90.0;
    for (var i = 0; i < 16; i++) {
      final hx = _hash01(i, 2.71);
      final hy = _hash01(i, 14.9);
      final hs = _hash01(i, 19.3);
      final speed = 14.0 + hs * 18.0;
      final rawY = (hy * spanY + t * speed) % spanY;
      final y = size.height + 45.0 - rawY;
      final sway = math.sin(t * (0.35 + hs * 0.35) + i * 1.8) * 16.0;
      final x = (hx * size.width + sway + size.width) % size.width;
      final r = 7.0 + hs * 16.0;
      final alpha = ((dark ? 0.24 : 0.18) * scale).clamp(0.0, 0.55);
      final col = colors[i % colors.length];
      final rect = Rect.fromCircle(center: Offset(x, y), radius: r);
      canvas.drawCircle(
        Offset(x, y),
        r,
        Paint()
          ..shader = RadialGradient(
            center: const Alignment(-0.3, -0.3),
            radius: 0.95,
            colors: [
              Colors.white.withValues(alpha: alpha * 0.72),
              col.withValues(alpha: alpha * 0.28),
              col.withValues(alpha: alpha * 0.58),
            ],
            stops: const [0.0, 0.62, 1.0],
          ).createShader(rect),
      );
      canvas.drawCircle(
        Offset(x, y),
        r,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 0.8
          ..color = Color.lerp(col, Colors.white, 0.45)!
              .withValues(alpha: alpha * 0.95),
      );
    }
  }

  @override
  bool shouldRepaint(covariant _AmbientMeshPainter oldDelegate) {
    return oldDelegate.elapsedSec != elapsedSec ||
        oldDelegate.isDark != isDark ||
        oldDelegate.baseBg != baseBg ||
        oldDelegate.blue != blue ||
        oldDelegate.indigo != indigo ||
        oldDelegate.teal != teal ||
        oldDelegate.accent4 != accent4 ||
        oldDelegate.showLanterns != showLanterns ||
        oldDelegate.showEmbers != showEmbers ||
        oldDelegate.showFireworks != showFireworks ||
        oldDelegate.showSnow != showSnow ||
        oldDelegate.showPetals != showPetals ||
        oldDelegate.showStars != showStars ||
        oldDelegate.showAurora != showAurora ||
        oldDelegate.showConfetti != showConfetti ||
        oldDelegate.showBubbles != showBubbles ||
        oldDelegate.animateEffects != animateEffects ||
        oldDelegate.fireworksConfig != fireworksConfig ||
        oldDelegate.particlesConfig != particlesConfig ||
        oldDelegate.crimsonBase != crimsonBase ||
        oldDelegate.amberBase != amberBase ||
        oldDelegate.accentBase != accentBase;
  }
}
