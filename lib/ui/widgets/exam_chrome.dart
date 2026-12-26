import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../theme/celst_theme.dart';
import 'live_waveform.dart';

/// Clean, minimalist single top bar adapting to desktop landscape vs mobile portrait.
/// Desktop: aligned to kDesktopMaxWidth with inline playback volume pill.
/// Mobile: compact bar with playback volume icon opening a clean bottom sheet.
class CelstTopBar extends StatelessWidget {
  final String title;
  final String? badge;
  final int activePart; // 0=home/soundcheck/intro, 1=A, 2=B, 3=C, 4=report
  final double volume;
  final ValueChanged<double>? onVolumeChanged;
  final VoidCallback? onExit;
  final bool showExit;
  final VoidCallback? onSkipStep;

  const CelstTopBar({
    super.key,
    required this.title,
    this.badge,
    required this.activePart,
    this.volume = 1.0,
    this.onVolumeChanged,
    this.onExit,
    this.showExit = false,
    this.onSkipStep,
  });

  void _openMobileVolumeSheet(BuildContext context) {
    final cb = onVolumeChanged;
    if (cb == null) return;
    var current = volume;
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: Colors.white,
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
                    const Icon(Icons.volume_up_rounded, size: 20, color: CelstColors.blueDark),
                    const SizedBox(width: 8),
                    const Text(
                      '放音音量',
                      style: TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: CelstColors.textPrimary,
                      ),
                    ),
                    const Spacer(),
                    Text(
                      '${(current * 100).round()}%',
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: CelstColors.blueDark,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Slider(
                  value: current,
                  activeColor: CelstColors.bluePrimary,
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

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);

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
        if (activePart >= 1 && activePart <= 3) _buildPartDots(activePart),
        if (desktop && onVolumeChanged != null) ...[
          const SizedBox(width: 14),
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
        ] else if (!desktop && onVolumeChanged != null) ...[
          const SizedBox(width: 4),
          IconButton(
            onPressed: () => _openMobileVolumeSheet(context),
            icon: const Icon(Icons.volume_up_rounded, color: Colors.white, size: 20),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
            tooltip: '放音音量',
          ),
        ],
        if (onSkipStep != null) ...[
          const SizedBox(width: 4),
          IconButton(
            onPressed: onSkipStep,
            icon: const Icon(Icons.skip_next_rounded, color: Colors.white, size: 22),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
            tooltip: '下一步',
          ),
        ],
      ],
    );

    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: kCelstSystemUiOverlayStyle,
      child: Container(
        width: double.infinity,
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            colors: [CelstColors.blueDark, CelstColors.bluePrimary],
          ),
        ),
        child: SafeArea(
          bottom: false,
          child: Container(
            height: desktop ? 56 : 48,
            padding: EdgeInsets.symmetric(horizontal: desktop ? 24 : 12),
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

  Widget _buildPartDots(int current) {
    const labels = ['A', 'B', 'C'];
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: List.generate(3, (i) {
        final idx = i + 1;
        final done = idx < current;
        final active = idx == current;
        return Container(
          margin: const EdgeInsets.only(left: 5),
          width: 22,
          height: 22,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: done
                ? CelstColors.green
                : (active ? Colors.white : Colors.white.withValues(alpha: 0.22)),
          ),
          child: done
              ? const Icon(Icons.check, size: 13, color: Colors.white)
              : Text(
                  labels[i],
                  style: TextStyle(
                    fontSize: 11.5,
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
  final List<double> waveLevels;

  const CelstExamFooter({
    super.key,
    required this.state,
    required this.statusTitle,
    required this.stageText,
    required this.progressRight,
    required this.progressPct,
    required this.remainingSec,
    this.waveLevels = const [],
  });

  @override
  Widget build(BuildContext context) {
    final desktop = isDesktopLandscape(context);
    final (bg, bd, fg, barColor) = switch (state) {
      ExamFooterState.record => (
          CelstColors.redBg,
          CelstColors.redBorder,
          CelstColors.red,
          CelstColors.red,
        ),
      ExamFooterState.prep => (
          CelstColors.orangeBg,
          CelstColors.orangeBorder,
          CelstColors.orangeDark,
          CelstColors.orange,
        ),
      ExamFooterState.listen => (
          CelstColors.infoBg,
          CelstColors.infoBorder,
          CelstColors.blueDark,
          CelstColors.bluePrimary,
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

    final timerWidget = Text(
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
        decoration: const BoxDecoration(
          color: Colors.white,
          border: Border(top: BorderSide(color: CelstColors.cardBorder, width: 1.5)),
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
                                color: const Color(0xFFF8FAFC),
                                borderRadius: BorderRadius.circular(6),
                                border: Border.all(color: CelstColors.greenBorder),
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
                              style: const TextStyle(
                                fontSize: 12.5,
                                fontWeight: FontWeight.w600,
                                color: CelstColors.textMuted,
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
                    value: progressPct.clamp(0.0, 1.0),
                    minHeight: 5,
                    backgroundColor: const Color(0xFFE2E8F0),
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
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.cardBorder, width: 1.5)),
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
                                style: const TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w600,
                                  color: CelstColors.textBody,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Text(
                              progressRight,
                              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: barColor),
                            ),
                          ],
                        ),
                        const SizedBox(height: 7),
                        ClipRRect(
                          borderRadius: BorderRadius.circular(999),
                          child: LinearProgressIndicator(
                            value: progressPct.clamp(0.0, 1.0),
                            minHeight: 7,
                            backgroundColor: const Color(0xFFE2E8F0),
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
                      color: const Color(0xFFF8FAFC),
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(
                        color: state == ExamFooterState.record
                            ? CelstColors.greenBorder
                            : CelstColors.cardBorder,
                      ),
                    ),
                    child: state == ExamFooterState.record
                        ? Row(
                            children: [
                              const Icon(Icons.mic, size: 15, color: CelstColors.green),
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
                        : const Center(
                            child: Text(
                              '麦克风待机',
                              style: TextStyle(
                                fontSize: 12,
                                color: CelstColors.textMuted,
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
