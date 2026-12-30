import 'package:flutter/material.dart';

import '../../core/fonts/glyph_guard.dart';
import '../../core/models/celst_paper.dart';
import '../../core/models/exam_result.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';

/// Displays a modern iOS Liquid Glass alert asking whether the user wants to
/// enter a newly generated AI paper or section right now.
///
/// Returns `true` when the user taps "立即进入", `false` on "稍后再说", or
/// `null` when dismissed.
Future<bool?> showAiPaperReadyDialog(
  BuildContext context, {
  required CelstPaper paper,
  required ExamSection section,
  ValueChanged<BuildContext>? onDialogContext,
}) async {
  await GlyphGuard.ensure(paper.title);
  if (!context.mounted) return null;
  return showDialog<bool>(
    context: context,
    barrierDismissible: true,
    builder: (ctx) {
      onDialogContext?.call(ctx);
      return AiPaperReadyDialog(paper: paper, section: section);
    },
  );
}

/// Shared exam mode chooser dialog used before entering full-paper sound check.
///
/// Returns `true` for strict exam mode, `false` for free practice mode, or
/// `null` if dismissed.
Future<bool?> showExamModeChoiceDialog(BuildContext context) async {
  if (!context.mounted) return null;
  return showDialog<bool>(
    context: context,
    builder: (ctx) {
      final p = CelstColors.of(ctx);
      return CelstAlertDialog(
        title: Text('是否进入考试模式？', style: IosText.headline(color: p.label)),
        content: Text(
          '考试模式中禁止跳步、禁止调节倍速、禁止暂停（可随时退出）；自由练习模式允许跳步与倍速调整。',
          textAlign: TextAlign.center,
          style: IosText.footnote(color: p.secondaryLabel).copyWith(height: 1.5),
        ),
        actions: [
          CelstAlertAction(
            label: const Text('自由练习'),
            onPressed: () => Navigator.of(ctx).pop(false),
          ),
          CelstAlertAction(
            label: const Text('进入考试模式'),
            isDefault: true,
            onPressed: () => Navigator.of(ctx).pop(true),
          ),
        ],
      );
    },
  );
}

class AiPaperReadyDialog extends StatelessWidget {
  static const Key dialogKey = ValueKey('ai-paper-ready-dialog');
  static const Key laterButtonKey = ValueKey('ai-paper-ready-later-btn');
  static const Key enterButtonKey = ValueKey('ai-paper-ready-enter-btn');

  final CelstPaper paper;
  final ExamSection section;

  const AiPaperReadyDialog({
    super.key,
    required this.paper,
    required this.section,
  });

  String _titleText() {
    return switch (section) {
      ExamSection.partA => 'Part A 专项已生成',
      ExamSection.partB => 'Part B 专项已生成',
      ExamSection.partC => 'Part C 专项已生成',
      ExamSection.full => 'AI 模拟卷已生成',
    };
  }

  String _bodyText() {
    final trimmed = paper.title.trim();
    if (section.isSectionTraining) {
      return trimmed.isNotEmpty
          ? '「$trimmed」已就绪，是否立即进入练习？'
          : 'AI ${section.shortLabel} 专项已就绪，是否立即进入练习？';
    }
    return trimmed.isNotEmpty
        ? '「$trimmed」已就绪，是否立即进入考试？'
        : 'AI 模拟卷已就绪，是否立即进入考试？';
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    return CelstAlertDialog(
      key: dialogKey,
      material: GlassMaterial.modal,
      scrollable: false,
      title: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.center,
        children: [
          CelstPillBadge(
            label: 'AI 已就绪',
            color: p.green,
            backgroundColor: p.greenBg,
            borderColor: p.greenBorder,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            leading: Icon(
              Icons.check_circle_rounded,
              size: 13,
              color: p.green,
            ),
          ),
          const SizedBox(height: IosSpacing.s12),
          Text(
            _titleText(),
            textAlign: TextAlign.center,
            style: IosText.headline(color: p.label),
          ),
        ],
      ),
      content: Text(
        _bodyText(),
        textAlign: TextAlign.center,
        style: IosText.footnote(color: p.secondaryLabel).copyWith(height: 1.5),
      ),
      actions: [
        CelstAlertAction(
          label: const Text('稍后再说', key: laterButtonKey),
          onPressed: () => Navigator.of(context).pop(false),
        ),
        CelstAlertAction(
          label: const Text('立即进入', key: enterButtonKey),
          isDefault: true,
          onPressed: () => Navigator.of(context).pop(true),
        ),
      ],
    );
  }
}
