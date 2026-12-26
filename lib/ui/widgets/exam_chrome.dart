import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../theme/celst_theme.dart';
import '../theme/theme_controller.dart';
import 'live_waveform.dart';

/// Clean, minimalist single top bar adapting to desktop landscape vs mobile portrait.
/// Desktop: aligned to kDesktopMaxWidth with inline playback volume pill.
/// Mobile: compact bar with playback volume icon opening a clean bottom sheet.
class CelstTopBar extends StatelessWidget {
  final String title;
  final String? badge;
  final int activePart; // 0=home/soundcheck/intro, 1=A, 2=B, 3=C, 4=report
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
    final p = CelstColors.of(context);
    var current = volume;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: p.dialogBg,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(14)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheet) => SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(20, 18, 20, 22),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Icon(Icons.volume_up_rounded, size: 20, color: p.accentDark),
                    const SizedBox(width: 8),
                    Text(
                      '放音音量',
                      style: TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: p.textPrimary,
                      ),
                    ),
                    const Spacer(),
                    Text(
                      '${(current * 100).round()}%',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: p.accentDark,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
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
        ),
      ),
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

    final row = Row(
      children: [
        if (showExit && onExit != null)
          IconButton(
            onPressed: onExit,
            icon: const Icon(Icons.arrow_back_ios_new, color: Colors.white, size: 17),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
            tooltip: '返回',
          )
        else
          Container(
            width: 30,
            height: 30,
            padding: const EdgeInsets.all(2),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(7),
            ),
            child: Image.asset(
              'assets/brand/logo.png',
              fit: BoxFit.contain,
              errorBuilder: (_, __, ___) => const Text(
                'GD',
                style: TextStyle(color: CelstColors.blueDark, fontWeight: FontWeight.w700, fontSize: 11),
              ),
            ),
          ),
        const SizedBox(width: 10),
        Expanded(
          child: Row(
            children: [
              Flexible(
                child: Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: Colors.white,
                    fontSize: desktop ? 17 : 15,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (badge != null && badge!.isNotEmpty) ...[
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                  decoration: BoxDecoration(
                    color: Colors.white.withValues(alpha: 0.18),
                    borderRadius: BorderRadius.circular(4),
                  ),
                  child: Text(
                    badge!,
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
        if (activePart >= 1 && activePart <= 3) _buildPartDots(activePart, desktop: desktop),
        if (onPlaybackSpeedChanged != null) ...[
          SizedBox(width: desktop ? 10 : 4),
          PopupMenuButton<double>(
            tooltip: '倍速',
            initialValue: playbackSpeed ?? 1.0,
            color: p.dialogBg,
            onSelected: onPlaybackSpeedChanged,
            itemBuilder: (_) => speedOptions.map((s) {
              final active = ((playbackSpeed ?? 1.0) - s).abs() < 0.01;
              return PopupMenuItem<double>(
                value: s,
                height: 38,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    SizedBox(
                      width: 20,
                      child: active
                          ? Icon(Icons.check_rounded, size: 16, color: p.accent)
                          : null,
                    ),
                    Text(
                      '${s.toStringAsFixed(1)}x',
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: active ? FontWeight.w700 : FontWeight.w500,
                        color: active ? p.accentDark : p.textPrimary,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
              );
            }).toList(),
            child: Container(
              height: desktop ? 30 : 26,
              padding: EdgeInsets.symmetric(horizontal: desktop ? 9 : 6),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.18),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Text(
                '${(playbackSpeed ?? 1.0).toStringAsFixed(1)}x',
                style: TextStyle(
                  color: Colors.white,
                  fontSize: desktop ? 11.5 : 10.5,
                  fontWeight: FontWeight.w700,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ),
          ),
        ],
        if (onTogglePause != null) ...[
          SizedBox(width: desktop ? 6 : 2),
          IconButton(
            onPressed: onTogglePause,
            icon: Icon(
              (isPaused ?? false) ? Icons.play_arrow_rounded : Icons.pause_rounded,
              color: Colors.white,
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
              color: Colors.black.withValues(alpha: 0.16),
              borderRadius: BorderRadius.circular(999),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.volume_up_rounded, color: Colors.white, size: 15),
                const SizedBox(width: 4),
                const Text(
                  '放音',
                  style: TextStyle(color: Colors.white, fontSize: 11.5, fontWeight: FontWeight.w600),
                ),
                SizedBox(
                  width: 84,
                  child: SliderTheme(
                    data: SliderTheme.of(context).copyWith(
                      trackHeight: 3,
                      thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 5),
                      overlayShape: SliderComponentShape.noOverlay,
                      activeTrackColor: Colors.white,
                      inactiveTrackColor: Colors.white38,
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
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      fontFeatures: [FontFeature.tabularFigures()],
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
            icon: const Icon(Icons.volume_up_rounded, color: Colors.white, size: 19),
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
            color: p.dialogBg,
            onSelected: (m) => themeCtrl.setMode(m),
            itemBuilder: (_) => const [
              (ThemeMode.system, '跟随系统', Icons.brightness_auto_rounded),
              (ThemeMode.light, '浅色模式', Icons.light_mode_rounded),
              (ThemeMode.dark, '深色模式', Icons.dark_mode_rounded),
            ].map((item) {
              final active = themeCtrl.mode == item.$1;
              return PopupMenuItem<ThemeMode>(
                value: item.$1,
                height: 40,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      item.$3,
                      size: 17,
                      color: active ? p.accent : p.textMuted,
                    ),
                    const SizedBox(width: 8),
                    Text(
                      item.$2,
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: active ? FontWeight.w700 : FontWeight.w500,
                        color: active ? p.accentDark : p.textPrimary,
                      ),
                    ),
                  ],
                ),
              );
            }).toList(),
            child: Container(
              width: desktop ? 34 : 30,
              height: desktop ? 34 : 30,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: Colors.white.withValues(alpha: 0.14),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Icon(
                _themeModeIcon(themeCtrl.mode),
                color: Colors.white,
                size: desktop ? 18 : 17,
              ),
            ),
          ),
        ],
        if (onSkipStep != null) ...[
          SizedBox(width: desktop ? 4 : 2),
          IconButton(
            onPressed: onSkipStep,
            icon: Icon(Icons.skip_next_rounded, color: Colors.white, size: desktop ? 22 : 20),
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

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: celstSystemUiOverlayStyle(Theme.of(context).brightness),
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          gradient: LinearGradient(
            colors: [p.topBarStart, p.topBarEnd],
          ),
        ),
        child: SafeArea(
          bottom: false,
          child: Container(
            height: desktop ? 56 : 48,
            padding: EdgeInsets.symmetric(horizontal: desktop ? 24 : 8),
            child: desktop
                ? Center(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: kDesktopMaxWidth),
                      child: row,
                    ),
                  )
                : row,
          ),
        ),
      ),
    );
  }

  Widget _buildPartDots(int current, {required bool desktop}) {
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
            color: done
                ? CelstColors.green
                : (active ? Colors.white : Colors.white.withValues(alpha: 0.22)),
          ),
          child: done
              ? Icon(Icons.check, size: desktop ? 13 : 11, color: Colors.white)
              : Text(
                  labels[i],
                  style: TextStyle(
                    fontSize: desktop ? 11.5 : 10,
                    fontWeight: FontWeight.w700,
                    color: active ? CelstColors.blueDark : Colors.white,
                  ),
                ),
        );
      }),
    );
  }
}

enum ExamFooterState { listen, prep, record }

/// Minimal responsive bottom status bar.
/// Desktop landscape: sleek single-row 74px bar aligned to kDesktopMaxWidth.
/// Mobile portrait: compact 2-row bar (status + waveform/stage + timer, thin progress bar).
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
        horizontal: desktop ? 14 : 9,
        vertical: desktop ? 8 : 5,
      ),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: bd),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (state == ExamFooterState.record)
            Container(
              width: 9,
              height: 9,
              decoration: const BoxDecoration(
                color: CelstColors.red,
                shape: BoxShape.circle,
              ),
            )
          else
            Icon(
              state == ExamFooterState.prep ? Icons.schedule : Icons.volume_up,
              size: 14,
              color: fg,
            ),
          const SizedBox(width: 5),
          Text(
            statusTitle,
            style: TextStyle(
              fontSize: desktop ? 14 : 12.5,
              fontWeight: FontWeight.w700,
              color: fg,
            ),
          ),
        ],
      ),
    );

    final timerWidget = isLoading
        ? SizedBox(
            width: desktop ? 26 : 22,
            height: desktop ? 26 : 22,
            child: CircularProgressIndicator(
              strokeWidth: 2.5,
              color: barColor,
            ),
          )
        : Text(
            formatMmSs(remainingSec),
            style: TextStyle(
              fontSize: desktop ? 26 : 22,
              fontWeight: FontWeight.w800,
              color: barColor,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          );

    if (!desktop) {
      return Container(
        width: double.infinity,
        decoration: BoxDecoration(
          color: p.surface,
          border: Border(top: BorderSide(color: p.border, width: 1.5)),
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
                              padding: const EdgeInsets.symmetric(horizontal: 6),
                              decoration: BoxDecoration(
                                color: p.surfaceAlt,
                                borderRadius: BorderRadius.circular(6),
                                border: Border.all(color: p.greenBorder),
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
                              style: TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w600,
                                color: p.textMuted,
                              ),
                            ),
                    ),
                    const SizedBox(width: 10),
                    timerWidget,
                  ],
                ),
                const SizedBox(height: 7),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: isLoading ? 0.0 : progressPct.clamp(0.0, 1.0),
                    minHeight: 5,
                    backgroundColor: p.progressTrack,
                    valueColor: AlwaysStoppedAnimation<Color>(barColor),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
    }

    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        color: p.surface,
        border: Border(top: BorderSide(color: p.border, width: 1.5)),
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
                                style: TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w600,
                                  color: p.textBody,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Text(
                              isLoading ? '加载中...' : (isPaused ? '已暂停' : progressRight),
                              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: barColor),
                            ),
                          ],
                        ),
                        const SizedBox(height: 7),
                        ClipRRect(
                          borderRadius: BorderRadius.circular(999),
                          child: LinearProgressIndicator(
                            value: isLoading ? 0.0 : progressPct.clamp(0.0, 1.0),
                            minHeight: 7,
                            backgroundColor: p.progressTrack,
                            valueColor: AlwaysStoppedAnimation<Color>(barColor),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 18),
                  Container(
                    width: 220,
                    height: 40,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                    decoration: BoxDecoration(
                      color: p.surfaceAlt,
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(
                        color: state == ExamFooterState.record
                            ? p.greenBorder
                            : p.border,
                      ),
                    ),
                    child: state == ExamFooterState.record && !isPaused
                        ? Row(
                            children: [
                              Icon(Icons.mic, size: 15, color: p.green),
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
                              style: TextStyle(
                                fontSize: 12,
                                color: p.textMuted,
                                fontWeight: FontWeight.w600,
                              ),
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
    );
  }
}
