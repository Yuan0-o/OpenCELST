import 'package:flutter/material.dart';

import '../../core/ai/ai_paper_service.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

/// High-contrast, frosted iOS progress card for AI paper generation.
/// Displays a capsule gradient progress bar, tabular percentage & timer,
/// engine badge, 6-step real-time checklist, and sanitized error box.
class AiGenerationProgressView extends StatelessWidget {
  final AiGenerationProgress progress;
  final int? elapsedSecOverride;
  final VoidCallback? onBackgroundContinue;

  const AiGenerationProgressView({
    super.key,
    required this.progress,
    this.elapsedSecOverride,
    this.onBackgroundContinue,
  });

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final disableAnim = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    final pct = (progress.progress.clamp(0.0, 1.0) * 100).round();
    final elapsed = elapsedSecOverride ?? progress.elapsedSec;
    final fillFrac = progress.failed
        ? progress.progress.clamp(0.05, 1.0)
        : progress.progress.clamp(0.03, 1.0);

    final badgeLabel = progress.queued
        ? '单并发队列 · 整卷与专项同队'
        : (progress.engineLabel.trim().isNotEmpty
            ? progress.engineLabel.trim()
            : (progress.isEstimated ? '估算进度' : '云端实时进度'));

    final barColors =
        progress.failed ? [p.red, p.orange] : [p.accent, p.teal, p.green];

    return GlassSurface(
      material: GlassMaterial.regular,
      shape: CelstShape.squircle(
        IosRadius.md,
        side: BorderSide(
          color: progress.failed ? p.redBorder : p.borderSubtle,
          width: 0.7,
        ),
      ),
      backdrop: false,
      sheen: false,
      elevated: false,
      padding: const EdgeInsets.all(IosSpacing.s12),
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
                  style: IosText.footnote(
                    color: progress.failed ? p.redText : p.label,
                  ).copyWith(fontWeight: FontWeight.w700),
                ),
              ),
              const SizedBox(width: IosSpacing.s8),
              Text(
                progress.queued
                    ? (progress.aheadCount > 0
                        ? '前方 ${progress.aheadCount} 人'
                        : '即将开始')
                    : '$pct%',
                style: IosText.subheadline(
                  color: progress.failed
                      ? p.red
                      : (progress.queued ? p.orange : p.accent),
                ).copyWith(
                  fontWeight: FontWeight.w700,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ),
          const SizedBox(height: IosSpacing.s8),
          Container(
            height: 7,
            decoration: BoxDecoration(
              color: p.fill,
              borderRadius: BorderRadius.circular(IosRadius.capsule),
            ),
            child: Align(
              alignment: Alignment.centerLeft,
              child: AnimatedFractionallySizedBox(
                duration: disableAnim
                    ? Duration.zero
                    : const Duration(milliseconds: 280),
                curve: Curves.easeOutCubic,
                widthFactor: fillFrac,
                child: Container(
                  height: 7,
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(IosRadius.capsule),
                    gradient: LinearGradient(colors: barColors),
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(height: IosSpacing.s8),
          Row(
            children: [
              CelstPillBadge(
                label: badgeLabel,
                color: p.accentDark,
                backgroundColor: p.accentSoft,
                borderColor: p.accentBorder,
                borderWidth: 0.6,
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                fontSize: 11,
                fontWeight: FontWeight.w600,
                tabular: false,
              ),
              const Spacer(),
              Icon(Icons.schedule_rounded, size: 13, color: p.secondaryLabel),
              const SizedBox(width: 3),
              Text(
                formatMmSs(elapsed),
                style: IosText.caption2(color: p.secondaryLabel).copyWith(
                  fontWeight: FontWeight.w600,
                  fontFeatures: IosText.tabular,
                ),
              ),
            ],
          ),
          if (progress.queued && progress.detail.trim().isNotEmpty) ...[
            const SizedBox(height: IosSpacing.s8),
            Text(
              progress.detail.trim(),
              style: IosText.caption1(color: p.secondaryLabel).copyWith(
                height: 1.4,
                fontFeatures: IosText.tabular,
              ),
            ),
          ],
          if (progress.steps.isNotEmpty) ...[
            const SizedBox(height: 10),
            Divider(height: 0.5, thickness: 0.5, color: p.separator),
            const SizedBox(height: IosSpacing.s8),
            ...progress.steps.map((step) => _buildStepRow(p, step)),
          ],
          if (progress.failed &&
              (progress.errorMessage?.trim().isNotEmpty ?? false)) ...[
            const SizedBox(height: IosSpacing.s8),
            Container(
              padding: const EdgeInsets.all(10),
              decoration: CelstShape.squircleDecoration(
                radius: IosRadius.xs,
                color: p.redBg,
                side: BorderSide(color: p.redBorder, width: 0.6),
              ),
              child: Text(
                progress.errorMessage!,
                style: IosText.caption1(color: p.redText)
                    .copyWith(height: 1.4, fontWeight: FontWeight.w600),
              ),
            ),
          ],
          if (!progress.failed &&
              progress.progress < 1.0 &&
              onBackgroundContinue != null) ...[
            const SizedBox(height: IosSpacing.s12),
            SizedBox(
              width: double.infinity,
              child: GlassButton(
                variant: GlassButtonVariant.glass,
                onPressed: onBackgroundContinue,
                child: const Text('后台继续'),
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
            strokeCap: StrokeCap.round,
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
          color: p.tertiaryLabel,
        ),
    };

    final titleColor = switch (step.status) {
      AiStepStatus.done => p.label,
      AiStepStatus.running => p.accent,
      AiStepStatus.failed => p.redText,
      AiStepStatus.pending => p.secondaryLabel,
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
                  style: IosText.caption1(color: titleColor).copyWith(
                    fontWeight: step.status == AiStepStatus.running
                        ? FontWeight.w600
                        : FontWeight.w400,
                  ),
                ),
                if (step.detail.trim().isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 1),
                    child: Text(
                      step.detail,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.caption2(
                        color: step.status == AiStepStatus.failed
                            ? p.redText
                            : p.secondaryLabel,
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
