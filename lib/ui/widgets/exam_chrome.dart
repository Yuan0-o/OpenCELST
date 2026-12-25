import 'package:flutter/material.dart';

import '../theme/celst_theme.dart';
import 'live_waveform.dart';

/// 56px deep blue top header matching docs/ui-preview/*.png
class CelstTopBar extends StatelessWidget {
  final String modeLabel;
  final double volume;
  final ValueChanged<double> onVolumeChanged;
  final String? candidateText;

  const CelstTopBar({
    super.key,
    required this.modeLabel,
    required this.volume,
    required this.onVolumeChanged,
    this.candidateText,
  });

  @override
  Widget build(BuildContext context) {
    final compact = MediaQuery.of(context).size.width < 920;
    return Container(
      height: 56,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          colors: [CelstColors.blueDark, CelstColors.bluePrimary],
        ),
        boxShadow: [
          BoxShadow(
            color: Color(0x360F2D5A),
            blurRadius: 6,
            offset: Offset(0, 2),
          ),
        ],
      ),
      child: Row(
        children: [
          Container(
            width: 32,
            height: 32,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: Colors.white.withValues(alpha: 0.18),
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: Colors.white.withValues(alpha: 0.35)),
            ),
            child: const Text(
              'GD',
              style: TextStyle(
                color: Colors.white,
                fontWeight: FontWeight.bold,
                fontSize: 13,
              ),
            ),
          ),
          const SizedBox(width: 10),
          Flexible(
            child: Text(
              compact ? '广东高考英语听说模拟' : '广东省普通高考英语听说模拟考试',
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Colors.white,
                fontSize: 17,
                fontWeight: FontWeight.w700,
                letterSpacing: 0.4,
              ),
            ),
          ),
          if (!compact) ...[
            const SizedBox(width: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
              decoration: BoxDecoration(
                color: Colors.white.withValues(alpha: 0.16),
                borderRadius: BorderRadius.circular(999),
                border: Border.all(color: Colors.white.withValues(alpha: 0.25)),
              ),
              child: Text(
                modeLabel,
                style: const TextStyle(color: Colors.white, fontSize: 12),
              ),
            ),
          ],
          const Spacer(),
          if (!compact)
            Container(
              height: 30,
              padding: const EdgeInsets.symmetric(horizontal: 10),
              decoration: BoxDecoration(
                color: Colors.black.withValues(alpha: 0.18),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.headphones, color: Colors.white, size: 15),
                  const SizedBox(width: 6),
                  const Text(
                    '耳机音量',
                    style: TextStyle(color: Colors.white, fontSize: 12),
                  ),
                  SizedBox(
                    width: 84,
                    child: SliderTheme(
                      data: SliderTheme.of(context).copyWith(
                        trackHeight: 3,
                        thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 6),
                        overlayShape: SliderComponentShape.noOverlay,
                        activeTrackColor: Colors.white,
                        inactiveTrackColor: Colors.white38,
                        thumbColor: Colors.white,
                      ),
                      child: Slider(
                        value: volume,
                        onChanged: onVolumeChanged,
                      ),
                    ),
                  ),
                  Text(
                    '${(volume * 100).round()}%',
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 12,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ],
              ),
            ),
          if (candidateText != null && !compact) ...[
            const SizedBox(width: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              decoration: BoxDecoration(
                color: Colors.white.withValues(alpha: 0.14),
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: Colors.white.withValues(alpha: 0.24)),
              ),
              child: Text(
                candidateText!,
                style: const TextStyle(color: Colors.white, fontSize: 12),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// 40px 5-step exam stage bar matching docs/ui-preview/*.png
class CelstStepBar extends StatelessWidget {
  final int activeIndex;
  final String metaText;
  final bool showSkipBadge;

  const CelstStepBar({
    super.key,
    required this.activeIndex,
    this.metaText = '卷面 60 分 · 按总分 ÷ 3 折算 20 分',
    this.showSkipBadge = false,
  });

  static const List<String> _labels = [
    '试音准备',
    'Part A 模仿朗读 (20分)',
    'Part B 角色扮演 (16分)',
    'Part C 故事复述 (24分)',
    '交卷评卷',
  ];

  @override
  Widget build(BuildContext context) {
    final compact = MediaQuery.of(context).size.width < 1020;
    return Container(
      height: 40,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(
        color: CelstColors.stepBarBg,
        border: Border(bottom: BorderSide(color: CelstColors.stepBarBorder)),
      ),
      child: Row(
        children: [
          Expanded(
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: List.generate(_labels.length, (i) {
                  final done = i < activeIndex;
                  final active = i == activeIndex;
                  return Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: active
                            ? BoxDecoration(
                                color: CelstColors.bluePrimary,
                                borderRadius: BorderRadius.circular(999),
                              )
                            : null,
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 18,
                              height: 18,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: done
                                    ? CelstColors.green
                                    : (active ? Colors.white : const Color(0xFFCBD5E1)),
                              ),
                              child: done
                                  ? const Icon(Icons.check, size: 12, color: Colors.white)
                                  : Text(
                                      '${i + 1}',
                                      style: TextStyle(
                                        fontSize: 11,
                                        fontWeight: FontWeight.bold,
                                        color: active ? CelstColors.blueDark : Colors.white,
                                      ),
                                    ),
                            ),
                            const SizedBox(width: 6),
                            Text(
                              _labels[i],
                              style: TextStyle(
                                fontSize: 12.5,
                                fontWeight: active ? FontWeight.w700 : FontWeight.w500,
                                color: done
                                    ? CelstColors.greenDark
                                    : (active ? Colors.white : CelstColors.textMuted),
                              ),
                            ),
                          ],
                        ),
                      ),
                      if (i < _labels.length - 1)
                        const Padding(
                          padding: EdgeInsets.symmetric(horizontal: 4),
                          child: Text('›', style: TextStyle(color: CelstColors.textSubtle)),
                        ),
                    ],
                  );
                }),
              ),
            ),
          ),
          if (!compact) ...[
            Text(
              metaText,
              style: const TextStyle(fontSize: 12, color: CelstColors.textBody),
            ),
            if (showSkipBadge) ...[
              const SizedBox(width: 10),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(color: CelstColors.infoBorder),
                ),
                child: const Text(
                  '练习辅助：可跳过等待',
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: CelstColors.blueDark,
                  ),
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

enum ExamFooterState { listen, prep, record }

/// 84px fixed exam bottom status/progress/waveform/timer bar.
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
    final compact = MediaQuery.of(context).size.width < 920;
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

    return Container(
      height: 84,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(
        color: Colors.white,
        border: Border(top: BorderSide(color: CelstColors.stepBarBorder, width: 2)),
      ),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
            decoration: BoxDecoration(
              color: bg,
              borderRadius: BorderRadius.circular(7),
              border: Border.all(color: bd, width: 1.2),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (state == ExamFooterState.record)
                  Container(
                    width: 11,
                    height: 11,
                    decoration: BoxDecoration(
                      color: CelstColors.red,
                      shape: BoxShape.circle,
                      boxShadow: [
                        BoxShadow(
                          color: CelstColors.red.withValues(alpha: 0.25),
                          spreadRadius: 3,
                        ),
                      ],
                    ),
                  )
                else
                  Icon(
                    state == ExamFooterState.prep ? Icons.schedule : Icons.volume_up,
                    size: 16,
                    color: fg,
                  ),
                const SizedBox(width: 8),
                Text(
                  statusTitle,
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: fg,
                  ),
                ),
              ],
            ),
          ),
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
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: barColor,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 7),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: progressPct.clamp(0.0, 1.0),
                    minHeight: 10,
                    backgroundColor: const Color(0xFFE2E8F0),
                    valueColor: AlwaysStoppedAnimation<Color>(barColor),
                  ),
                ),
              ],
            ),
          ),
          if (!compact) ...[
            const SizedBox(width: 16),
            Container(
              width: state == ExamFooterState.record ? 270 : 210,
              height: 46,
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
                        const SizedBox(width: 4),
                        const Text(
                          '收音正常',
                          style: TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                            color: CelstColors.greenDark,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: LiveWaveform(
                            levels: waveLevels,
                            barCount: 28,
                            height: 30,
                            active: true,
                          ),
                        ),
                      ],
                    )
                  : const Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Icon(Icons.mic_off_outlined, size: 15, color: CelstColors.textSubtle),
                        SizedBox(width: 6),
                        Text(
                          '麦克风待命中（嘀声后开启）',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: CelstColors.textMuted,
                          ),
                        ),
                      ],
                    ),
            ),
          ],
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
          Container(
            width: 118,
            padding: const EdgeInsets.only(left: 14),
            decoration: const BoxDecoration(
              border: Border(left: BorderSide(color: Color(0xFFE2E8F0))),
            ),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text(
                  timerLabel,
                  style: const TextStyle(fontSize: 11.5, color: CelstColors.textMuted),
                ),
                Text(
                  formatMmSs(remainingSec),
                  style: TextStyle(
                    fontSize: 29,
                    fontWeight: FontWeight.w800,
                    color: barColor,
                    height: 1.1,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
