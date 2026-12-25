import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import 'live_waveform.dart';

/// Clean, compact single top bar (48px on exam screens, zero clutter).
class CelstTopBar extends StatelessWidget {
  final String title;
  final int activePart; // 0=setup, 1=A, 2=B, 3=C, 4=report
  final double volume;
  final ValueChanged<double>? onVolumeChanged;
  final VoidCallback? onExit;
  final bool showExit;

  const CelstTopBar({
    super.key,
    required this.title,
    required this.activePart,
    this.volume = 1.0,
    this.onVolumeChanged,
    this.onExit,
    this.showExit = false,
  });

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.of(context).size.width;
    final compact = width < 720;

    return Container(
      height: compact ? 48 : 54,
      padding: EdgeInsets.symmetric(horizontal: compact ? 12 : 20),
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          colors: [CelstColors.blueDark, CelstColors.bluePrimary],
        ),
      ),
      child: Row(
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
              width: 28,
              height: 28,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: Colors.white.withValues(alpha: 0.2),
                borderRadius: BorderRadius.circular(5),
              ),
              child: const Text(
                'GD',
                style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 12),
              ),
            ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                color: Colors.white,
                fontSize: compact ? 15 : 17,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          if (activePart >= 1 && activePart <= 3) _buildPartDots(activePart),
          if (!compact && onVolumeChanged != null) ...[
            const SizedBox(width: 12),
            Container(
              height: 28,
              padding: const EdgeInsets.symmetric(horizontal: 10),
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.16),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.volume_up, color: Colors.white, size: 15),
                  SizedBox(
                    width: 80,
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
                  Text(
                    '${(volume * 100).round()}%',
                    style: const TextStyle(color: Colors.white, fontSize: 11.5, fontWeight: FontWeight.w700),
                  ),
                ],
              ),
            ),
          ],
        ],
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

/// Responsive bottom status bar.
/// Mobile (<720px): clean 2-row bar showing status, LIVE waveform, countdown, and progress (never hidden!).
/// Desktop (>=720px): sleek single row.
class CelstExamFooter extends StatelessWidget {
  final ExamFooterState state;
  final String statusTitle;
  final String progressLeft;
  final String progressRight;
  final double progressPct;
  final String timerLabel;
  final int remainingSec;
  final List<double> waveLevels;
  final bool showSkipButton;
  final VoidCallback? onSkip;

  const CelstExamFooter({
    super.key,
    required this.state,
    required this.statusTitle,
    required this.progressLeft,
    required this.progressRight,
    required this.progressPct,
    required this.timerLabel,
    required this.remainingSec,
    this.waveLevels = const [],
    this.showSkipButton = false,
    this.onSkip,
  });

  @override
  Widget build(BuildContext context) {
    final compact = MediaQuery.of(context).size.width < 720;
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
        horizontal: compact ? 8 : 14,
        vertical: compact ? 5 : 8,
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
              fontSize: compact ? 12.5 : 14.5,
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
        fontSize: compact ? 22 : 28,
        fontWeight: FontWeight.w800,
        color: barColor,
        fontFeatures: const [FontFeature.tabularFigures()],
      ),
    );

    if (compact) {
      return Container(
        padding: const EdgeInsets.fromLTRB(12, 8, 12, 10),
        decoration: const BoxDecoration(
          color: Colors.white,
          border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 1.5)),
        ),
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
                            borderRadius: BorderRadius.circular(5),
                            border: Border.all(color: CelstColors.greenBorder),
                          ),
                          child: LiveWaveform(
                            levels: waveLevels,
                            barCount: 16,
                            height: 22,
                            active: true,
                          ),
                        )
                      : Text(
                          progressLeft,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 12, color: CelstColors.textMuted),
                        ),
                ),
                if (showSkipButton && onSkip != null) ...[
                  const SizedBox(width: 6),
                  TextButton(
                    onPressed: onSkip,
                    style: TextButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                      minimumSize: const Size(0, 30),
                      backgroundColor: CelstColors.infoBg,
                      foregroundColor: CelstColors.blueDark,
                    ),
                    child: const Text('跳过', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                  ),
                ],
                const SizedBox(width: 8),
                timerWidget,
              ],
            ),
            const SizedBox(height: 6),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: progressPct.clamp(0.0, 1.0),
                minHeight: 6,
                backgroundColor: const Color(0xFFE2E8F0),
                valueColor: AlwaysStoppedAnimation<Color>(barColor),
              ),
            ),
          ],
        ),
      );
    }

    return Container(
      height: 78,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 1.5)),
      ),
      child: Row(
        children: [
          statusPill,
          const SizedBox(width: 16),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        progressLeft,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 12.5,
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
                const SizedBox(height: 6),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: progressPct.clamp(0.0, 1.0),
                    minHeight: 8,
                    backgroundColor: const Color(0xFFE2E8F0),
                    valueColor: AlwaysStoppedAnimation<Color>(barColor),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(width: 16),
          Container(
            width: 220,
            height: 42,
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
                          height: 28,
                          active: true,
                        ),
                      ),
                    ],
                  )
                : const Center(
                    child: Text(
                      '麦克风待命中',
                      style: TextStyle(fontSize: 12, color: CelstColors.textMuted, fontWeight: FontWeight.w600),
                    ),
                  ),
          ),
          if (showSkipButton && onSkip != null) ...[
            const SizedBox(width: 12),
            OutlinedButton(
              onPressed: onSkip,
              style: OutlinedButton.styleFrom(
                foregroundColor: CelstColors.blueDark,
                side: const BorderSide(color: CelstColors.infoBorder),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
              child: const Text('跳过此步', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700)),
            ),
          ],
          const SizedBox(width: 14),
          SizedBox(
            width: 96,
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text(timerLabel, style: const TextStyle(fontSize: 11, color: CelstColors.textMuted)),
                timerWidget,
              ],
            ),
          ),
        ],
      ),
    );
  }
}
