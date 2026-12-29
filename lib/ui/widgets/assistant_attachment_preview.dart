import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../core/ai/assistant_attachment.dart';
import '../../core/auth/auth_http_client.dart';
import '../../core/browser/in_app_browser_download.dart';
import '../../core/browser/in_app_browser_store.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';

String _formatBytes(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(2)} MB';
}

Future<void> showAssistantAttachmentPreview(
  BuildContext context, {
  required AssistantAttachment attachment,
  required String apiBaseUrl,
  required String? authToken,
  Uint8List? localBytes,
}) {
  return showDialog<void>(
    context: context,
    builder: (_) => _AssistantAttachmentPreviewDialog(
      attachment: attachment,
      apiBaseUrl: apiBaseUrl,
      authToken: authToken,
      localBytes: localBytes,
    ),
  );
}

class _AssistantAttachmentPreviewDialog extends StatefulWidget {
  final AssistantAttachment attachment;
  final String apiBaseUrl;
  final String? authToken;
  final Uint8List? localBytes;

  const _AssistantAttachmentPreviewDialog({
    required this.attachment,
    required this.apiBaseUrl,
    required this.authToken,
    this.localBytes,
  });

  @override
  State<_AssistantAttachmentPreviewDialog> createState() =>
      _AssistantAttachmentPreviewDialogState();
}

class _AssistantAttachmentPreviewDialogState
    extends State<_AssistantAttachmentPreviewDialog> {
  Uint8List? _bytes;
  bool _loading = false;
  String? _error;

  String _resolveUrl(String rel) {
    final trimmed = rel.trim();
    if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
      return trimmed;
    }
    final base = widget.apiBaseUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (trimmed.startsWith('/')) return '$base$trimmed';
    return '$base/$trimmed';
  }

  bool get _isTextPreviewable {
    final m = widget.attachment.mimeType.toLowerCase();
    if (m.startsWith('text/') ||
        m.contains('json') ||
        m.contains('xml') ||
        m.contains('markdown')) {
      return true;
    }
    final n = widget.attachment.name.toLowerCase();
    for (final ext in const [
      '.txt', '.md', '.json', '.csv', '.py', '.dart', '.js', '.ts', '.yaml', '.yml', '.log'
    ]) {
      if (n.endsWith(ext)) return true;
    }
    return false;
  }

  @override
  void initState() {
    super.initState();
    _bytes = widget.localBytes;
    if (_bytes == null && (widget.attachment.isImage || _isTextPreviewable)) {
      _loadRemote();
    }
  }

  Future<void> _loadRemote() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final client = createAuthHttpClient();
    try {
      final url = _resolveUrl(widget.attachment.url);
      final headers = <String, String>{
        if (widget.authToken != null && widget.authToken!.isNotEmpty)
          'Authorization': 'Bearer ${widget.authToken}',
      };
      final resp = await client
          .get(Uri.parse(url), headers: headers)
          .timeout(const Duration(seconds: 25));
      if (!mounted) return;
      if (resp.statusCode == 200) {
        setState(() {
          _bytes = resp.bodyBytes;
          _loading = false;
        });
      } else {
        setState(() {
          _error = '预览加载失败（HTTP ${resp.statusCode}）';
          _loading = false;
        });
      }
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _error = '预览加载失败';
        _loading = false;
      });
    } finally {
      client.close();
    }
  }

  void _download() {
    final dlUrl = _resolveUrl(
      widget.attachment.downloadUrl.isNotEmpty
          ? widget.attachment.downloadUrl
          : widget.attachment.url,
    );
    InAppBrowserStore.instance.enqueueDownload(
      BrowserDownloadRequest(
        url: dlUrl,
        suggestedFilename: widget.attachment.name,
        mimeType: widget.attachment.mimeType,
      ),
    );
    CelstToast.show(context, '已开始下载 ${widget.attachment.name}');
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final att = widget.attachment;
    return Dialog(
      backgroundColor: Colors.transparent,
      insetPadding: const EdgeInsets.all(20),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 520, maxHeight: 620),
        child: GlassSurface(
          material: GlassMaterial.modal,
          shape: CelstShape.squircle(IosRadius.xl),
          padding: const EdgeInsets.all(IosSpacing.s16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          att.name,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.headline(color: p.label),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '${att.mimeType} · ${_formatBytes(att.size)}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.caption1(color: p.secondaryLabel)
                              .copyWith(fontFeatures: IosText.tabular),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    icon: Icon(Icons.close_rounded, color: p.secondaryLabel),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ],
              ),
              const SizedBox(height: IosSpacing.s12),
              Flexible(
                child: Container(
                  constraints: const BoxConstraints(minHeight: 160),
                  alignment: Alignment.center,
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.md,
                    color: p.tertiaryFill,
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: _loading
                      ? const CircularProgressIndicator()
                      : _error != null
                          ? Text(_error!, style: IosText.footnote(color: p.redText))
                          : (att.isImage && _bytes != null)
                              ? InteractiveViewer(
                                  child: Image.memory(
                                    _bytes!,
                                    fit: BoxFit.contain,
                                    errorBuilder: (_, __, ___) => Text(
                                      '图片无法预览',
                                      style: IosText.footnote(color: p.secondaryLabel),
                                    ),
                                  ),
                                )
                              : (_isTextPreviewable && _bytes != null)
                                  ? SingleChildScrollView(
                                      padding: const EdgeInsets.all(IosSpacing.s12),
                                      child: SelectableText(
                                        String.fromCharCodes(_bytes!.take(24000)),
                                        style: IosText.caption1(color: p.label)
                                            .copyWith(height: 1.5),
                                      ),
                                    )
                                  : Column(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Icon(
                                          Icons.insert_drive_file_rounded,
                                          size: 48,
                                          color: p.accent,
                                        ),
                                        const SizedBox(height: 8),
                                        Text(
                                          '点击下方按钮下载查看',
                                          style: IosText.footnote(
                                            color: p.secondaryLabel,
                                          ),
                                        ),
                                      ],
                                    ),
                ),
              ),
              const SizedBox(height: IosSpacing.s12),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  GlassButton(
                    variant: GlassButtonVariant.glass,
                    onPressed: () => Navigator.of(context).pop(),
                    child: const Text('关闭'),
                  ),
                  const SizedBox(width: 10),
                  GlassButton(
                    variant: GlassButtonVariant.filled,
                    onPressed: _download,
                    child: const Text('下载'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
