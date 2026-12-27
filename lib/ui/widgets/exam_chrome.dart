import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../theme/theme_controller.dart';
import 'live_waveform.dart';

/// Translucent iOS chrome top navigation bar adapting to desktop landscape vs mobile portrait.
///
/// Preserves exact height invariants tested across portrait/landscape safe areas:
/// 48px (+ safe top) on portrait mobile, 56px (+ safe top) on desktop landscape.
class CelstTopBar extends StatelessWidget {
  static const Key inlineTitleKey = Key('celst-topbar-inline-title');

  final String title;
  final String? badge;
  final int activePart; // 0=home/soundcheck/intro, 1=A, 2=B, 3=C, 4=report
  final double inlineTitleOpacity;
  final bool showVolumeControl;
  final double volume;
  final ValueChanged<double>? onVolumeChanged;
  final double? playbackSpeed;
  final ValueChanged<double>? onPlaybackSpeedChanged;
  final bool? isPaused;
  final VoidCallback? onTogglePause;
  final VoidCallback? onExit;
  final bool showExit;
  final VoidCallback? onSkipStep;

  static const List<double> speedOptions = [0.8, 1.0, 1.2, 1.5];

  const CelstTopBar({
    super.key,
    required this.title,
    this.badge,
    required this.activePart,
    this.inlineTitleOpacity = 1.0,
    this.showVolumeControl = false,
    this.volume = 1.0,
    this.onVolumeChanged,
    this.playbackSpeed,
    this.onPlaybackSpeedChanged,
    this.isPaused,
    this.onTogglePause,
    this.onExit,
    this.showExit = false,
    this.onSkipStep,
  });

  void _openMobileVolumeSheet(BuildContext context) {
    final cb = onVolumeChanged;
    if (!showVolumeControl || cb == null) return;
    var current = volume;
    showCelstSheet<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return StatefulBuilder(
          builder: (ctx, setSheet) => Padding(
            padding: const EdgeInsets.fromLTRB(20, 8, 20, 24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(Icons.volume_up_rounded, size: 20, color: p.accent),
                    const SizedBox(width: 8),
                    Text(
                      '放音音量',
                      style: IosText.headline(color: p.label),
                    ),
                    const Spacer(),
                    Text(
                      '${(current * 100).round()}%',
                      style: IosText.subheadline(color: p.accent).copyWith(
                        fontWeight: FontWeight.w600,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Slider(
                  value: current,
                  activeColor: p.accent,
                  onChanged: (v) {
                    setSheet(() => current = v);
                    cb(v);
                  },
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  IconData _themeModeIcon(ThemeMode mode) => switch (mode) {
        ThemeMode.light => Icons.light_mode_rounded,
        ThemeMode.dark => Icons.dark_mode_rounded,
        ThemeMode.system => Icons.brightness_auto_rounded,
      };

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);
    final themeCtrl = ThemeControllerScope.maybeOf(context);
    final canShowVolume = showVolumeControl && onVolumeChanged != null;
    final showThemeButton = activePart == 0 &&
        !canShowVolume &&
        onSkipStep == null &&
        themeCtrl != null;

    final clampedOpacity = inlineTitleOpacity.clamp(0.0, 1.0);
    final titleAndBadgeRow = Row(
      children: [
        Flexible(
          child: Text(
            title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: (desktop
                    ? IosText.headline(color: p.label)
                    : IosText.callout(color: p.label))
                .copyWith(
              fontWeight: FontWeight.w700,
              letterSpacing: -0.25,
            ),
          ),
        ),
        if (badge != null && badge!.isNotEmpty) ...[
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
            decoration: BoxDecoration(
              color: p.fill,
              borderRadius: BorderRadius.circular(IosRadius.capsule),
              border: Border.all(color: p.borderSubtle, width: 0.5),
            ),
            child: Text(
              badge!,
              style: IosText.caption2(color: p.secondaryLabel)
                  .copyWith(fontWeight: FontWeight.w600),
            ),
          ),
        ],
      ],
    );

    final brandMark = Container(
      width: 30,
      height: 30,
      padding: const EdgeInsets.all(2),
      alignment: Alignment.center,
      decoration: CelstShape.squircleDecoration(
        radius: 7,
        color: p.isDark ? IosColors.secondaryGroupedBgDark : Colors.white,
        side: BorderSide(color: p.separator, width: 0.5),
      ),
      child: Image.asset(
        'assets/brand/logo.png',
        fit: BoxFit.contain,
        errorBuilder: (_, __, ___) => Text(
          'GD',
          style: IosText.caption2(color: p.accent).copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );

    final row = Row(
      children: [
        if (showExit && onExit != null) ...[
          IconButton(
            onPressed: onExit,
            icon: Icon(Icons.arrow_back_ios_new, color: p.accent, size: 17),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
            tooltip: '返回',
          ),
          const SizedBox(width: 10),
          Expanded(child: titleAndBadgeRow),
        ] else
          Expanded(
            child: IgnorePointer(
              ignoring: clampedOpacity < 0.05,
              child: Opacity(
                key: CelstTopBar.inlineTitleKey,
                opacity: clampedOpacity,
                child: Row(
                  children: [
                    brandMark,
                    const SizedBox(width: 10),
                    Expanded(child: titleAndBadgeRow),
                  ],
                ),
              ),
            ),
          ),
        if (activePart >= 1 && activePart <= 3)
          _buildPartDots(p, activePart, desktop: desktop),
        if (onPlaybackSpeedChanged != null) ...[
          SizedBox(width: desktop ? 10 : 4),
          PopupMenuButton<double>(
            tooltip: '倍速',
            initialValue: playbackSpeed ?? 1.0,
            color: GlassSpec.of(GlassMaterial.thick).tint(isDark: p.isDark),
            onSelected: (v) {
              triggerIosHaptic(selection: true);
              onPlaybackSpeedChanged?.call(v);
            },
            itemBuilder: (_) => speedOptions.map((s) {
              final active = ((playbackSpeed ?? 1.0) - s).abs() < 0.01;
              return PopupMenuItem<double>(
                value: s,
                height: IosSpacing.s44,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      '${s.toStringAsFixed(1)}x',
                      style: IosText.subheadline(
                        color: active ? p.accent : p.label,
                      ).copyWith(
                        fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                    const SizedBox(width: 16),
                    SizedBox(
                      width: 18,
                      child: active
                          ? Icon(Icons.check_rounded, size: 17, color: p.accent)
                          : null,
                    ),
                  ],
                ),
              );
            }).toList(),
            child: Container(
              height: desktop ? 30 : 26,
              padding: EdgeInsets.symmetric(horizontal: desktop ? 10 : 7),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: p.fill,
                borderRadius: BorderRadius.circular(IosRadius.capsule),
              ),
              child: Text(
                '${(playbackSpeed ?? 1.0).toStringAsFixed(1)}x',
                style: TextStyle(
                  color: p.accent,
                  fontSize: desktop ? 12 : 11,
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ),
          ),
        ],
        if (onTogglePause != null) ...[
          SizedBox(width: desktop ? 6 : 2),
          IconButton(
            onPressed: () {
              triggerIosHaptic(selection: true);
              onTogglePause?.call();
            },
            icon: Icon(
              (isPaused ?? false)
                  ? Icons.play_arrow_rounded
                  : Icons.pause_rounded,
              color: p.accent,
              size: desktop ? 22 : 20,
            ),
            padding: EdgeInsets.zero,
            constraints: BoxConstraints(
              minWidth: desktop ? 34 : 28,
              minHeight: desktop ? 34 : 28,
            ),
            tooltip: (isPaused ?? false) ? '继续' : '暂停',
          ),
        ],
        if (desktop && canShowVolume) ...[
          const SizedBox(width: 10),
          Container(
            height: 30,
            padding: const EdgeInsets.symmetric(horizontal: 10),
            decoration: BoxDecoration(
              color: p.fill,
              borderRadius: BorderRadius.circular(IosRadius.capsule),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.volume_up_rounded, color: p.accent, size: 15),
                const SizedBox(width: 4),
                Text(
                  '放音',
                  style: TextStyle(
                    color: p.label,
                    fontSize: 11.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                SizedBox(
                  width: 84,
                  child: SliderTheme(
                    data: SliderTheme.of(context).copyWith(
                      trackHeight: 3,
                      thumbShape:
                          const RoundSliderThumbShape(enabledThumbRadius: 6),
                      overlayShape: SliderComponentShape.noOverlay,
                      activeTrackColor: p.accent,
                      inactiveTrackColor: p.tertiaryLabel,
                      thumbColor: Colors.white,
                    ),
                    child: Slider(value: volume, onChanged: onVolumeChanged),
                  ),
                ),
                SizedBox(
                  width: 34,
                  child: Text(
                    '${(volume * 100).round()}%',
                    textAlign: TextAlign.right,
                    style: TextStyle(
                      color: p.secondaryLabel,
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      fontFeatures: IosText.tabular,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ] else if (!desktop && canShowVolume) ...[
          const SizedBox(width: 2),
          IconButton(
            onPressed: () => _openMobileVolumeSheet(context),
            icon: Icon(Icons.volume_up_rounded, color: p.accent, size: 19),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
            tooltip: '放音音量',
          ),
        ],
        if (showThemeButton) ...[
          SizedBox(width: desktop ? 6 : 2),
          PopupMenuButton<ThemeMode>(
            tooltip: '外观主题',
            initialValue: themeCtrl.mode,
            color: GlassSpec.of(GlassMaterial.thick).tint(isDark: p.isDark),
            onSelected: (m) {
              triggerIosHaptic(selection: true);
              themeCtrl.setMode(m);
            },
            itemBuilder: (_) => const [
              (ThemeMode.system, '跟随系统', Icons.brightness_auto_rounded),
              (ThemeMode.light, '浅色模式', Icons.light_mode_rounded),
              (ThemeMode.dark, '深色模式', Icons.dark_mode_rounded),
            ].map((item) {
              final active = themeCtrl.mode == item.$1;
              return PopupMenuItem<ThemeMode>(
                value: item.$1,
                height: IosSpacing.s44,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      item.$3,
                      size: 17,
                      color: active ? p.accent : p.secondaryLabel,
                    ),
                    const SizedBox(width: 8),
                    Text(
                      item.$2,
                      style: IosText.subheadline(
                        color: active ? p.accent : p.label,
                      ).copyWith(
                        fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                      ),
                    ),
                    if (active) ...[
                      const SizedBox(width: 12),
                      Icon(Icons.check_rounded, size: 16, color: p.accent),
                    ],
                  ],
                ),
              );
            }).toList(),
            child: Container(
              width: desktop ? 34 : 30,
              height: desktop ? 34 : 30,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: p.fill,
                borderRadius: BorderRadius.circular(IosRadius.capsule),
              ),
              child: Icon(
                _themeModeIcon(themeCtrl.mode),
                color: p.accent,
                size: desktop ? 18 : 17,
              ),
            ),
          ),
        ],
        if (onSkipStep != null) ...[
          SizedBox(width: desktop ? 4 : 2),
          IconButton(
            onPressed: onSkipStep,
            icon: Icon(
              Icons.skip_next_rounded,
              color: p.accent,
              size: desktop ? 22 : 20,
            ),
            padding: EdgeInsets.zero,
            constraints: BoxConstraints(
              minWidth: desktop ? 34 : 28,
              minHeight: desktop ? 34 : 28,
            ),
            tooltip: '下一步',
          ),
        ],
      ],
    );

    final barContent = SafeArea(
      bottom: false,
      child: Container(
        height: desktop ? 56 : 48,
        padding: EdgeInsets.symmetric(horizontal: desktop ? 24 : 10),
        child: desktop
            ? Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
                  child: row,
                ),
              )
            : row,
      ),
    );

    final chromeBackdrop = GlassSurface(
      material: GlassMaterial.chrome,
      shape: const RoundedRectangleBorder(),
      sheen: false,
      elevated: false,
      child: Container(
        width: double.infinity,
        foregroundDecoration: BoxDecoration(
          border: Border(
            bottom: BorderSide(color: p.separator, width: 0.5),
          ),
        ),
        child: clampedOpacity >= 0.999 ? barContent : const SizedBox.expand(),
      ),
    );

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: celstSystemUiOverlayStyle(Theme.of(context).brightness),
      child: clampedOpacity >= 0.999
          ? chromeBackdrop
          : Stack(
              children: [
                if (clampedOpacity > 0.001)
                  Positioned.fill(
                    child: IgnorePointer(
                      child: Opacity(
                        opacity: clampedOpacity,
                        child: chromeBackdrop,
                      ),
                    ),
                  ),
                SizedBox(width: double.infinity, child: barContent),
              ],
            ),
    );
  }

  Widget _buildPartDots(CelstPalette p, int current, {required bool desktop}) {
    const labels = ['A', 'B', 'C'];
    final dotSize = desktop ? 22.0 : 18.0;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: List.generate(3, (i) {
        final idx = i + 1;
        final done = idx < current;
        final active = idx == current;
        return Container(
          margin: EdgeInsets.only(left: desktop ? 5 : 3),
          width: dotSize,
          height: dotSize,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: done ? p.green : (active ? p.accent : p.fill),
          ),
          child: done
              ? Icon(Icons.check_rounded,
                  size: desktop ? 13 : 11, color: Colors.white)
              : Text(
                  labels[i],
                  style: TextStyle(
                    fontSize: desktop ? 11 : 10,
                    fontWeight: FontWeight.w700,
                    color: active ? Colors.white : p.secondaryLabel,
                  ),
                ),
        );
      }),
    );
  }
}

enum ExamFooterState { listen, prep, record }

/// Frosted chrome bottom status bar for active exams.
/// Desktop landscape: single-row 74px bar aligned to kDesktopMaxWidth.
/// Mobile portrait: compact 2-row bar with capsule status, waveform/stage, timer, and progress bar.
class CelstExamFooter extends StatelessWidget {
  final ExamFooterState state;
  final String statusTitle;
  final String stageText;
  final String progressRight;
  final double progressPct;
  final int remainingSec;
  final bool isLoading;
  final bool isPaused;
  final List<double> waveLevels;

  const CelstExamFooter({
    super.key,
    required this.state,
    required this.statusTitle,
    required this.stageText,
    required this.progressRight,
    required this.progressPct,
    required this.remainingSec,
    this.isLoading = false,
    this.isPaused = false,
    this.waveLevels = const [],
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final p = CelstColors.of(context);
    final (bg, bd, fg, barColor) = switch (state) {
      ExamFooterState.record => (
          p.redBg,
          p.redBorder,
          p.redText,
          p.red,
        ),
      ExamFooterState.prep => (
          p.orangeBg,
          p.orangeBorder,
          p.orangeText,
          p.orange,
        ),
      ExamFooterState.listen => (
          p.infoBg,
          p.infoBorder,
          p.accentDark,
          p.accent,
        ),
    };

    final statusPill = Container(
      padding: EdgeInsets.symmetric(
        horizontal: desktop ? 14 : 10,
        vertical: desktop ? 7 : 5,
      ),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        border: Border.all(color: bd, width: 0.7),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (state == ExamFooterState.record)
            _BreathingDot(color: p.red, active: !isPaused)
          else
            Icon(
              state == ExamFooterState.prep
                  ? Icons.schedule_rounded
                  : Icons.volume_up_rounded,
              size: 14,
              color: fg,
            ),
          const SizedBox(width: 5),
          Text(
            statusTitle,
            style: TextStyle(
              fontSize: desktop ? 14 : 12.5,
              fontWeight: FontWeight.w600,
              color: fg,
            ),
          ),
        ],
      ),
    );

    final timerWidget = isLoading
        ? SizedBox(
            width: desktop ? 24 : 20,
            height: desktop ? 24 : 20,
            child: CircularProgressIndicator(
              strokeWidth: 2.5,
              strokeCap: StrokeCap.round,
              color: p.secondaryLabel,
            ),
          )
        : Text(
            formatMmSs(remainingSec),
            style: TextStyle(
              fontSize: desktop ? 26 : 22,
              fontWeight: FontWeight.w700,
              color: barColor,
              fontFeatures: IosText.tabular,
            ),
          );

    if (!desktop) {
      return GlassSurface(
        material: GlassMaterial.chrome,
        shape: const RoundedRectangleBorder(),
        sheen: false,
        elevated: false,
        child: Container(
          width: double.infinity,
          decoration: BoxDecoration(
            border: Border(top: BorderSide(color: p.separator, width: 0.5)),
          ),
          child: SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Row(
                    children: [
                      statusPill,
                      const SizedBox(width: 8),
                      Expanded(
                        child: state == ExamFooterState.record
                            ? Container(
                                height: 30,
                                padding:
                                    const EdgeInsets.symmetric(horizontal: 8),
                                decoration: BoxDecoration(
                                  color: p.fill,
                                  borderRadius:
                                      BorderRadius.circular(IosRadius.capsule),
                                ),
                                child: LiveWaveform(
                                  levels: waveLevels,
                                  barCount: 18,
                                  height: 22,
                                  active: true,
                                ),
                              )
                            : Text(
                                stageText,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: IosText.caption1(color: p.secondaryLabel)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                      ),
                      const SizedBox(width: 10),
                      timerWidget,
                    ],
                  ),
                  const SizedBox(height: 7),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    child: LinearProgressIndicator(
                      value: isLoading ? 0.0 : progressPct.clamp(0.0, 1.0),
                      minHeight: 5,
                      backgroundColor: p.fill,
                      valueColor: AlwaysStoppedAnimation<Color>(barColor),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    return GlassSurface(
      material: GlassMaterial.chrome,
      shape: const RoundedRectangleBorder(),
      sheen: false,
      elevated: false,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: p.separator, width: 0.5)),
        ),
        child: SafeArea(
          top: false,
          child: Container(
            height: 74,
            padding: const EdgeInsets.symmetric(horizontal: 24),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
                child: Row(
                  children: [
                    statusPill,
                    const SizedBox(width: 18),
                    Expanded(
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: Text(
                                  stageText,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: IosText.footnote(color: p.textBody)
                                      .copyWith(fontWeight: FontWeight.w600),
                                ),
                              ),
                              const SizedBox(width: 8),
                              Text(
                                isLoading
                                    ? '加载中...'
                                    : (isPaused ? '已暂停' : progressRight),
                                style: IosText.caption1(color: barColor)
                                    .copyWith(
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: IosText.tabular,
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 7),
                          ClipRRect(
                            borderRadius:
                                BorderRadius.circular(IosRadius.capsule),
                            child: LinearProgressIndicator(
                              value:
                                  isLoading ? 0.0 : progressPct.clamp(0.0, 1.0),
                              minHeight: 6,
                              backgroundColor: p.fill,
                              valueColor:
                                  AlwaysStoppedAnimation<Color>(barColor),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 18),
                    Container(
                      width: 220,
                      height: 40,
                      padding: const EdgeInsets.symmetric(horizontal: 12),
                      decoration: BoxDecoration(
                        color: p.fill,
                        borderRadius: BorderRadius.circular(IosRadius.capsule),
                      ),
                      child: state == ExamFooterState.record && !isPaused
                          ? Row(
                              children: [
                                Icon(Icons.mic_rounded, size: 15, color: p.red),
                                const SizedBox(width: 6),
                                Expanded(
                                  child: LiveWaveform(
                                    levels: waveLevels,
                                    barCount: 24,
                                    height: 26,
                                    active: true,
                                  ),
                                ),
                              ],
                            )
                          : Center(
                              child: Text(
                                isPaused ? '已暂停' : '麦克风待机',
                                style: IosText.caption1(color: p.secondaryLabel)
                                    .copyWith(fontWeight: FontWeight.w600),
                              ),
                            ),
                    ),
                    const SizedBox(width: 18),
                    SizedBox(
                      width: 86,
                      child: Align(
                        alignment: Alignment.centerRight,
                        child: timerWidget,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _BreathingDot extends StatefulWidget {
  final Color color;
  final bool active;

  const _BreathingDot({required this.color, required this.active});

  @override
  State<_BreathingDot> createState() => _BreathingDotState();
}

class _BreathingDotState extends State<_BreathingDot>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1200),
      lowerBound: 0.45,
      upperBound: 1.0,
      value: 1.0,
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(covariant _BreathingDot oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.active != widget.active) _sync();
  }

  void _sync() {
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final run = widget.active && !disableAnim;
    if (run && !_ctrl.isAnimating) {
      _ctrl.repeat(reverse: true);
    } else if (!run && _ctrl.isAnimating) {
      _ctrl.stop();
      _ctrl.value = 1.0;
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: _ctrl,
      child: Container(
        width: 9,
        height: 9,
        decoration: BoxDecoration(
          color: widget.color,
          shape: BoxShape.circle,
        ),
      ),
    );
  }
}
