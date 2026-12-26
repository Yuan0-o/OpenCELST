import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../theme/celst_theme.dart';

/// High-contrast, theme-aware progress card for AI paper generation.
/// Displays a solid progress track (never transparent), percentage, elapsed time,
/// engine/mode badge, 6-step real-time checklist, and sanitized error box.
class AiGenerationProgressView extends StatelessWidget {
  final AiGenerationProgress progress;
  final int? elapsedSecOverride;

  const AiGenerationProgressView({
    super.key,
    required this.progress,
    this.elapsedSecOverride,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final pct = (progress.progress.clamp(0.0, 1.0) * 100).round();
    final elapsed = elapsedSecOverride ?? progress.elapsedSec;
    final fillFrac = progress.failed
        ? progress.progress.clamp(0.05, 1.0)
        : progress.progress.clamp(0.03, 1.0);

    final badgeLabel = progress.engineLabel.trim().isNotEmpty
        ? progress.engineLabel.trim()
        : (progress.isEstimated ? '估算进度' : '云端实时进度');

    final barColors = progress.failed
        ? [p.red, const Color(0xFFF97316)]
        : [p.accent, const Color(0xFF06B6D4), p.green];

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: p.surfaceAlt,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: progress.failed ? p.redBorder : p.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  progress.failed
                      ? '生成未完成'
                      : (progress.progress >= 1.0
                          ? '生成完成'
                          : progress.stageLabel),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    color: progress.failed ? p.redText : p.textPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                '$pct%',
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w800,
                  color: progress.failed ? p.red : p.accentDark,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Container(
            height: 8,
            decoration: BoxDecoration(
              color: p.progressTrack,
              borderRadius: BorderRadius.circular(999),
            ),
            child: Align(
              alignment: Alignment.centerLeft,
              child: FractionallySizedBox(
                widthFactor: fillFrac,
                child: Container(
                  height: 8,
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(999),
                    gradient: LinearGradient(colors: barColors),
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: p.infoBg,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: p.infoBorder),
                ),
                child: Text(
                  badgeLabel,
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                    color: p.accentDark,
                  ),
                ),
              ),
              const Spacer(),
              Icon(Icons.schedule_rounded, size: 13, color: p.textMuted),
              const SizedBox(width: 3),
              Text(
                formatMmSs(elapsed),
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: p.textMuted,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ],
          ),
          if (progress.steps.isNotEmpty) ...[
            const SizedBox(height: 10),
            Divider(height: 1, color: p.divider),
            const SizedBox(height: 8),
            ...progress.steps.map((step) => _buildStepRow(p, step)),
          ],
          if (progress.failed &&
              (progress.errorMessage?.trim().isNotEmpty ?? false)) ...[
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.all(9),
              decoration: BoxDecoration(
                color: p.redBg,
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: p.redBorder),
              ),
              child: Text(
                progress.errorMessage!,
                style: TextStyle(
                  fontSize: 11.5,
                  height: 1.4,
                  color: p.redText,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildStepRow(CelstPalette p, AiGenerationStep step) {
    final Widget leading = switch (step.status) {
      AiStepStatus.done => Icon(
          Icons.check_circle_rounded,
          size: 15,
          color: p.green,
        ),
      AiStepStatus.running => SizedBox(
          width: 14,
          height: 14,
          child: CircularProgressIndicator(
            strokeWidth: 2,
            color: p.accent,
          ),
        ),
      AiStepStatus.failed => Icon(
          Icons.cancel_rounded,
          size: 15,
          color: p.red,
        ),
      AiStepStatus.pending => Icon(
          Icons.radio_button_unchecked_rounded,
          size: 14,
          color: p.textSubtle,
        ),
    };

    final titleColor = switch (step.status) {
      AiStepStatus.done => p.textPrimary,
      AiStepStatus.running => p.accentDark,
      AiStepStatus.failed => p.redText,
      AiStepStatus.pending => p.textMuted,
    };

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3.5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 1),
            child: SizedBox(width: 16, child: Center(child: leading)),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  step.label,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: step.status == AiStepStatus.running
                        ? FontWeight.w700
                        : FontWeight.w500,
                    color: titleColor,
                  ),
                ),
                if (step.detail.trim().isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 1),
                    child: Text(
                      step.detail,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 10.5,
                        color: step.status == AiStepStatus.failed
                            ? p.redText
                            : p.textMuted,
                      ),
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
