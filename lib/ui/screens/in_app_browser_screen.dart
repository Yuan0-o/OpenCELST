import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import '../../core/fonts/glyph_guard.dart';
import '../../core/navigation/online_assessment_router.dart';
import '../../core/update/external_url_opener.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/in_app_web_view.dart';

/// Returns from the in-app browser back to the root OpenCELST app when
/// navigating to the online evaluation site (`app.opencelst.cv` or its legacy
/// auth/issue redirect subdomains).
void returnToAppFromOnlineAssessment(
  BuildContext context,
  String url, {
  ValueChanged<String>? onReturnToApp,
}) {
  final evt = OnlineAssessmentRouter.instance.requestReturn(url);
  onReturnToApp?.call(url);
  final messenger = ScaffoldMessenger.maybeOf(context);
  final nav = Navigator.maybeOf(context);
  if (nav != null && nav.canPop()) {
    nav.popUntil((route) => route.isFirst);
  }
  messenger
    ?..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: Text(
          evt.target == OnlineAssessmentTarget.issue
              ? '已返回应用内问题反馈'
              : '已返回应用内测评',
        ),
      ),
    );
}

/// Opens [url] inside OpenCELST's single-process in-app lightweight browser.
/// Online evaluation URLs jump straight back into the app instead.
Future<void> openInAppBrowser(
  BuildContext context,
  String url, {
  String? title,
}) async {
  final clean = url.trim();
  if (clean.isEmpty) return;
  if (isOnlineAssessmentUrl(clean)) {
    returnToAppFromOnlineAssessment(context, clean);
    return;
  }
  await Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => InAppBrowserScreen(
        initialUrl: clean,
        initialTitle: title,
      ),
    ),
  );
}

/// Single-process in-app browser screen:
/// - Android / iOS / macOS: native `webview_flutter` embedded inside this route.
/// - Web: sandboxed `HtmlElementView` iframe.
/// - Windows / Linux: lightweight HTTP reader rendering headings, text & links
///   directly inside the app window (zero extra OS background process).
class InAppBrowserScreen extends StatefulWidget {
  final String initialUrl;
  final String? initialTitle;
  final ValueChanged<String>? onReturnToApp;
  final http.Client? httpClient;
  final bool? useWebViewOverride;

  const InAppBrowserScreen({
    super.key,
    required this.initialUrl,
    this.initialTitle,
    this.onReturnToApp,
    this.httpClient,
    this.useWebViewOverride,
  });

  @override
  State<InAppBrowserScreen> createState() => _InAppBrowserScreenState();
}

class _InAppBrowserScreenState extends State<InAppBrowserScreen> {
  InAppWebControllerHandle? _webCtrl;
  late String _currentUrl;
  late String _title;
  double _progress = 0.0;
  bool _loadError = false;
  bool _returnedToApp = false;

  // Lightweight reader state for Windows / Linux fallback
  final List<String> _readerHistory = [];
  int _readerHistoryIndex = -1;
  bool _readerLoading = false;
  List<_ReaderBlock> _readerBlocks = const [];

  bool get _useWebView => widget.useWebViewOverride ?? isNativeWebViewSupported;

  void _handleOnlineAssessmentUrl(String rawUrl) {
    if (_returnedToApp || !mounted) return;
    _returnedToApp = true;
    returnToAppFromOnlineAssessment(
      context,
      rawUrl,
      onReturnToApp: widget.onReturnToApp,
    );
  }

  @override
  void initState() {
    super.initState();
    _currentUrl = widget.initialUrl.trim();
    _title = (widget.initialTitle ?? '').trim().isNotEmpty
        ? widget.initialTitle!.trim()
        : (Uri.tryParse(_currentUrl)?.host ?? '浏览网页');
    if (isOnlineAssessmentUrl(_currentUrl)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _handleOnlineAssessmentUrl(_currentUrl);
      });
      return;
    }
    if (!_useWebView) {
      _loadReaderUrl(_currentUrl, pushHistory: true);
    }
  }

  Future<void> _loadReaderUrl(String url, {bool pushHistory = true}) async {
    if (isOnlineAssessmentUrl(url)) {
      _handleOnlineAssessmentUrl(url);
      return;
    }
    final uri = Uri.tryParse(url);
    if (uri == null || !uri.hasScheme) return;
    if (mounted) {
      setState(() {
        _currentUrl = url;
        _readerLoading = true;
        _loadError = false;
        _progress = 0.25;
      });
    }
    try {
      const headers = {'Accept': 'text/html,text/plain,*/*'};
      final resp = await (widget.httpClient != null
              ? widget.httpClient!.get(uri, headers: headers)
              : http.get(uri, headers: headers))
          .timeout(const Duration(seconds: 15));
      if (!mounted || _returnedToApp) return;
      final effectiveUrl = resp.request?.url.toString() ?? url;
      if (isOnlineAssessmentUrl(effectiveUrl)) {
        _handleOnlineAssessmentUrl(effectiveUrl);
        return;
      }
      if (resp.statusCode >= 300 && resp.statusCode < 400) {
        final locHeader = resp.headers['location']?.trim();
        if (locHeader != null && locHeader.isNotEmpty) {
          final resolvedLoc = uri.resolve(locHeader).toString();
          if (isOnlineAssessmentUrl(resolvedLoc)) {
            _handleOnlineAssessmentUrl(resolvedLoc);
            return;
          }
        }
      }
      if (resp.statusCode >= 200 && resp.statusCode < 400) {
        final raw = utf8.decode(resp.bodyBytes, allowMalformed: true);
        final metaRefreshUrl = _extractMetaRefreshUrl(raw, uri);
        if (metaRefreshUrl != null && isOnlineAssessmentUrl(metaRefreshUrl)) {
          _handleOnlineAssessmentUrl(metaRefreshUrl);
          return;
        }
        final parsed = _parseHtmlToBlocks(raw, uri);
        final nextTitle = parsed.title.isNotEmpty ? parsed.title : (uri.host);
        await GlyphGuard.ensure(
          '$nextTitle ${parsed.blocks.take(40).map((b) => b.text).join(' ')}',
        );
        if (!mounted || _returnedToApp) return;
        setState(() {
          _title = nextTitle;
          _readerBlocks = parsed.blocks;
          _readerLoading = false;
          _progress = 1.0;
          if (pushHistory) {
            if (_readerHistoryIndex < _readerHistory.length - 1) {
              _readerHistory.removeRange(
                _readerHistoryIndex + 1,
                _readerHistory.length,
              );
            }
            _readerHistory.add(url);
            _readerHistoryIndex = _readerHistory.length - 1;
          }
        });
      } else {
        setState(() {
          _readerLoading = false;
          _loadError = true;
          _progress = 1.0;
        });
      }
    } catch (_) {
      if (!mounted || _returnedToApp) return;
      setState(() {
        _readerLoading = false;
        _loadError = true;
        _progress = 1.0;
      });
    }
  }

  Future<void> _goBack() async {
    if (_useWebView && _webCtrl != null) {
      if (await _webCtrl!.canGoBack()) {
        await _webCtrl!.goBack();
        return;
      }
    } else if (!_useWebView && _readerHistoryIndex > 0) {
      _readerHistoryIndex -= 1;
      await _loadReaderUrl(
        _readerHistory[_readerHistoryIndex],
        pushHistory: false,
      );
      return;
    }
    if (mounted) Navigator.of(context).maybePop();
  }

  Future<void> _goForward() async {
    if (_useWebView && _webCtrl != null) {
      if (await _webCtrl!.canGoForward()) {
        await _webCtrl!.goForward();
      }
    } else if (!_useWebView &&
        _readerHistoryIndex >= 0 &&
        _readerHistoryIndex < _readerHistory.length - 1) {
      _readerHistoryIndex += 1;
      await _loadReaderUrl(
        _readerHistory[_readerHistoryIndex],
        pushHistory: false,
      );
    }
  }

  Future<void> _reload() async {
    if (_useWebView && _webCtrl != null) {
      setState(() {
        _loadError = false;
        _progress = 0.2;
      });
      await _webCtrl!.reload();
    } else {
      await _loadReaderUrl(_currentUrl, pushHistory: false);
    }
  }

  Future<void> _copyLink() async {
    await Clipboard.setData(ClipboardData(text: _currentUrl));
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('已复制链接')),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = CelstColors.of(context);
    final host = Uri.tryParse(_currentUrl)?.host ?? _currentUrl;
    return Scaffold(
      backgroundColor: p.canvasBg,
      appBar: AppBar(
        backgroundColor: p.chromeBg,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        leading: IconButton(
          tooltip: '关闭',
          icon: Icon(Icons.close_rounded, color: p.label),
          onPressed: () => Navigator.of(context).maybePop(),
        ),
        title: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              _title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: IosText.headline(color: p.label).copyWith(fontSize: 15),
            ),
            Text(
              host,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: IosText.caption2(color: p.secondaryLabel),
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: '返回',
            icon: Icon(Icons.arrow_back_ios_new_rounded, size: 17, color: p.label),
            onPressed: _goBack,
          ),
          IconButton(
            tooltip: '前进',
            icon: Icon(Icons.arrow_forward_ios_rounded, size: 17, color: p.label),
            onPressed: _goForward,
          ),
          IconButton(
            tooltip: '刷新',
            icon: Icon(Icons.refresh_rounded, size: 20, color: p.label),
            onPressed: _reload,
          ),
          IconButton(
            tooltip: '复制链接',
            icon: Icon(Icons.link_rounded, size: 20, color: p.label),
            onPressed: _copyLink,
          ),
          if (kIsWeb)
            IconButton(
              tooltip: '外部打开',
              icon: Icon(Icons.open_in_new_rounded, size: 19, color: p.label),
              onPressed: () => openExternalUrl(_currentUrl),
            ),
        ],
        bottom: _progress > 0 && _progress < 1.0
            ? PreferredSize(
                preferredSize: const Size.fromHeight(2),
                child: LinearProgressIndicator(
                  value: _progress,
                  minHeight: 2,
                  color: p.accent,
                  backgroundColor: p.fill,
                ),
              )
            : null,
      ),
      body: (_returnedToApp || isOnlineAssessmentUrl(_currentUrl))
          ? const Center(child: CircularProgressIndicator())
          : _loadError
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: GlassSurface(
                      backdrop: false,
                      shape: CelstShape.squircle(IosRadius.lg),
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Icons.wifi_off_rounded, size: 40, color: p.secondaryLabel),
                          const SizedBox(height: 12),
                          Text('网页加载失败', style: IosText.headline(color: p.label)),
                          const SizedBox(height: 16),
                          Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              GlassButton(
                                variant: GlassButtonVariant.filled,
                                onPressed: _reload,
                                child: const Text('重试'),
                              ),
                              const SizedBox(width: 10),
                              GlassButton(
                                variant: GlassButtonVariant.glass,
                                onPressed: _copyLink,
                                child: const Text('复制链接'),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                )
              : _useWebView
                  ? buildInAppWebView(
                      url: _currentUrl,
                      onTitleChanged: (t) {
                        if (mounted && t.isNotEmpty) setState(() => _title = t);
                      },
                      onUrlChanged: (u) {
                        if (u.isEmpty) return;
                        if (isOnlineAssessmentUrl(u)) {
                          _handleOnlineAssessmentUrl(u);
                          return;
                        }
                        if (mounted) setState(() => _currentUrl = u);
                      },
                      onProgressChanged: (v) {
                        if (mounted) setState(() => _progress = v);
                      },
                      onControllerReady: (ctrl) => _webCtrl = ctrl,
                      onError: () {
                        if (mounted && !_returnedToApp) {
                          setState(() => _loadError = true);
                        }
                      },
                      onInterceptOnlineAssessment: _handleOnlineAssessmentUrl,
                    )
                  : _buildReaderBody(p),
    );
  }

  Widget _buildReaderBody(CelstPalette p) {
    if (_readerLoading) {
      return const Center(child: CircularProgressIndicator());
    }
    return ListView.separated(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 32),
      itemCount: _readerBlocks.length,
      separatorBuilder: (_, __) => const SizedBox(height: 10),
      itemBuilder: (context, idx) {
        final b = _readerBlocks[idx];
        if (b.href != null && b.href!.isNotEmpty) {
          return Material(
            color: p.secondaryGroupedBg,
            shape: CelstShape.squircle(
              IosRadius.sm,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            child: InkWell(
              customBorder: CelstShape.squircle(IosRadius.sm),
              onTap: () => _loadReaderUrl(b.href!, pushHistory: true),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                child: Row(
                  children: [
                    Icon(Icons.link_rounded, size: 16, color: p.accent),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        b.text,
                        style: IosText.subheadline(color: p.accent)
                            .copyWith(fontWeight: FontWeight.w500),
                      ),
                    ),
                    Icon(Icons.chevron_right_rounded, size: 18, color: p.tertiaryLabel),
                  ],
                ),
              ),
            ),
          );
        }
        return Text(
          b.text,
          style: b.isHeading
              ? IosText.title3(color: p.label)
              : IosText.subheadline(color: p.textBody),
        );
      },
    );
  }
}

class _ReaderBlock {
  final String text;
  final bool isHeading;
  final String? href;

  const _ReaderBlock({
    required this.text,
    this.isHeading = false,
    this.href,
  });
}

class _ParsedHtml {
  final String title;
  final List<_ReaderBlock> blocks;

  const _ParsedHtml(this.title, this.blocks);
}

String? _extractMetaRefreshUrl(String rawHtml, Uri baseUri) {
  final metaRe = RegExp(
    r'''<meta[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["']([^"']+)["']''',
    caseSensitive: false,
  );
  final altMetaRe = RegExp(
    r'''<meta[^>]*content\s*=\s*["']([^"']+)["'][^>]*http-equiv\s*=\s*["']?refresh["']?''',
    caseSensitive: false,
  );
  final match = metaRe.firstMatch(rawHtml) ?? altMetaRe.firstMatch(rawHtml);
  if (match == null) return null;
  final content = match.group(1) ?? '';
  final urlMatch =
      RegExp(r'''url\s*=\s*['"]?([^'">\s]+)''', caseSensitive: false)
          .firstMatch(content);
  if (urlMatch == null) return null;
  final rawTarget = urlMatch.group(1)?.trim() ?? '';
  if (rawTarget.isEmpty) return null;
  try {
    return baseUri.resolve(rawTarget).toString();
  } catch (_) {
    return null;
  }
}

_ParsedHtml _parseHtmlToBlocks(String rawHtml, Uri baseUri) {
  String decodeEntities(String s) => s
      .replaceAll('&nbsp;', ' ')
      .replaceAll('&amp;', '&')
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&quot;', '"')
      .replaceAll('&#39;', "'")
      .replaceAll('&middot;', '·');

  final titleMatch =
      RegExp(r'<title[^>]*>([\s\S]*?)</title>', caseSensitive: false)
          .firstMatch(rawHtml);
  final title = titleMatch != null
      ? decodeEntities(titleMatch.group(1)!.replaceAll(RegExp(r'<[^>]+>'), '')).trim()
      : '';

  var cleaned = rawHtml
      .replaceAll(RegExp(r'<script[\s\S]*?</script>', caseSensitive: false), ' ')
      .replaceAll(RegExp(r'<style[\s\S]*?</style>', caseSensitive: false), ' ')
      .replaceAll(RegExp(r'<noscript[\s\S]*?</noscript>', caseSensitive: false), ' ')
      .replaceAll(RegExp(r'<!--[\s\S]*?-->'), ' ');

  final blocks = <_ReaderBlock>[];
  final tokenRe = RegExp(
    r'<(h[1-3]|p|li|a)([^>]*)>([\s\S]*?)</\1>',
    caseSensitive: false,
  );
  final hrefRe = RegExp(r'''href\s*=\s*["']([^"']+)["']''', caseSensitive: false);

  for (final m in tokenRe.allMatches(cleaned)) {
    final tag = m.group(1)!.toLowerCase();
    final attrs = m.group(2) ?? '';
    final inner = decodeEntities(
      m.group(3)!.replaceAll(RegExp(r'<[^>]+>'), ' '),
    ).replaceAll(RegExp(r'\s+'), ' ').trim();
    if (inner.isEmpty) continue;
    if (tag == 'a') {
      final hm = hrefRe.firstMatch(attrs);
      if (hm != null) {
        final resolved = baseUri.resolve(hm.group(1)!).toString();
        if (resolved.startsWith('http://') || resolved.startsWith('https://')) {
          blocks.add(_ReaderBlock(text: inner, href: resolved));
        }
      }
      continue;
    }
    blocks.add(
      _ReaderBlock(
        text: tag == 'li' ? '• $inner' : inner,
        isHeading: tag.startsWith('h'),
      ),
    );
  }
  if (blocks.isEmpty) {
    final plain = decodeEntities(cleaned.replaceAll(RegExp(r'<[^>]+>'), ' '))
        .replaceAll(RegExp(r'\s+'), ' ')
        .trim();
    if (plain.isNotEmpty) {
      blocks.add(_ReaderBlock(text: plain.substring(0, plain.length.clamp(0, 6000))));
    }
  }
  return _ParsedHtml(title, blocks);
}
