import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import '../../core/browser/in_app_browser_download.dart';
import '../../core/browser/in_app_browser_downloader.dart';
import '../../core/browser/in_app_browser_store.dart';
import '../../core/fonts/glyph_guard.dart';
import '../../core/navigation/online_assessment_router.dart';
import '../../core/update/external_url_opener.dart';
import '../ios/ios_ui.dart';
import '../theme/celst_theme.dart';
import '../theme/ios_tokens.dart';
import '../theme/squircle.dart';
import '../widgets/back_navigation_guard.dart';
import '../widgets/in_app_web_view.dart';

const String kBrowserHomeUrl = 'https://www.bing.com';

@visibleForTesting
bool isBingHomeUrl(String rawUrl) {
  final uri = Uri.tryParse(rawUrl.trim());
  if (uri == null || uri.host.isEmpty) return false;
  final h = uri.host.toLowerCase();
  if (h != 'bing.com' && !h.endsWith('.bing.com')) return false;
  final path = uri.path.trim().toLowerCase();
  if (path.isNotEmpty &&
      path != '/' &&
      path != '/index.html' &&
      path != '/hp') {
    return false;
  }
  final q = uri.queryParameters['q'];
  return q == null || q.trim().isEmpty;
}

class _BrowserTab {
  final String id;
  String url;
  String title;
  double progress = 0.0;
  bool loadError = false;
  bool canGoBack = false;
  bool canGoForward = false;
  InAppWebControllerHandle? webCtrl;
  final List<String> readerHistory = [];
  int readerHistoryIndex = -1;
  bool readerLoading = false;
  List<_ReaderBlock> readerBlocks = const [];

  _BrowserTab({
    required this.id,
    required this.url,
    required this.title,
  });
}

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
  final nav = Navigator.maybeOf(context);
  final toastContext = nav?.context ?? context;
  if (nav != null && nav.canPop()) {
    nav.popUntil((route) => route.isFirst);
  }
  CelstToast.show(
    toastContext,
    evt.target == OnlineAssessmentTarget.issue
        ? '已返回应用内问题反馈'
        : '已返回应用内测评',
  );
}

/// Opens [url] inside OpenCELST's Chrome-style single-process in-app browser on
/// native platforms. Web builds never use the in-app browser and open external
/// URLs in a new browser tab instead (falling back to copying the link).
/// Online evaluation URLs jump straight back into the app instead.
Future<void> openInAppBrowser(
  BuildContext context,
  String url, {
  String? title,
  bool? isWebOverride,
  Future<bool> Function(String url)? externalUrlOpener,
}) async {
  final clean = url.trim();
  if (clean.isEmpty) return;
  if (isOnlineAssessmentUrl(clean)) {
    returnToAppFromOnlineAssessment(context, clean);
    return;
  }
  final isWeb = isWebOverride ?? kIsWeb;
  if (isWeb) {
    var opened = false;
    try {
      opened = await (externalUrlOpener ?? openExternalUrl)(clean);
    } catch (_) {
      opened = false;
    }
    if (!opened) {
      try {
        await Clipboard.setData(ClipboardData(text: clean));
      } catch (_) {}
      if (!context.mounted) return;
      CelstToast.show(context, '已复制链接，请在浏览器中打开：$clean');
    }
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

/// Chrome-style single-process in-app browser screen:
/// - Android / iOS / MacOS: native `webview_flutter` with Chrome UA, JS download
///   bridge, and system/streaming download handling.
/// - Windows / Linux: lightweight HTTP reader rendering headings, text & links
///   directly inside the app window, streaming binary/attachment responses to disk.
/// - Web: does not use the in-app browser; opens external URLs in a new browser
///   tab (or copies them) and exits immediately.
class InAppBrowserScreen extends StatefulWidget {
  final String initialUrl;
  final String? initialTitle;
  final ValueChanged<String>? onReturnToApp;
  final http.Client? httpClient;
  final bool? useWebViewOverride;
  final String? downloadDirectoryOverride;
  final bool? isWebOverride;
  final Future<bool> Function(String url)? externalUrlOpener;

  const InAppBrowserScreen({
    super.key,
    required this.initialUrl,
    this.initialTitle,
    this.onReturnToApp,
    this.httpClient,
    this.useWebViewOverride,
    this.downloadDirectoryOverride,
    this.isWebOverride,
    this.externalUrlOpener,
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
  bool _webCanGoBack = false;
  bool _webCanGoForward = false;
  bool _desktopMode = false;
  bool _exiting = false;
  bool _handlingBack = false;

  // Omnibox state
  late final TextEditingController _omniboxController;
  final FocusNode _omniboxFocus = FocusNode();
  bool _omniboxEditing = false;

  // Custom clean Start Page search state (engine: Bing)
  final TextEditingController _homeSearchController = TextEditingController();
  final FocusNode _homeSearchFocus = FocusNode();

  // Multi-tab state (keeps tabs alive inside IndexedStack)
  final List<_BrowserTab> _tabs = [];
  int _activeTabIndex = 0;
  int _tabSeq = 0;

  // Per-tab lightweight reader getters for Windows / Linux fallback
  List<String> get _readerHistory => _activeTab?.readerHistory ?? const [];
  int get _readerHistoryIndex => _activeTab?.readerHistoryIndex ?? -1;
  bool get _readerLoading => _activeTab?.readerLoading ?? false;
  List<_ReaderBlock> get _readerBlocks => _activeTab?.readerBlocks ?? const [];

  // Download manager state
  final List<BrowserDownloadItem> _downloads = [];
  final Map<String, BrowserDownloadCancellationToken> _cancelTokens = {};
  final ValueNotifier<int> _downloadsVersion = ValueNotifier<int>(0);
  int _downloadSeq = 0;
  String? _bannerDownloadId;

  _BrowserTab? get _activeTab =>
      (_tabs.isNotEmpty && _activeTabIndex >= 0 && _activeTabIndex < _tabs.length)
          ? _tabs[_activeTabIndex]
          : null;

  void _exitBrowser() {
    if (_exiting || !mounted) return;
    _exiting = true;
    _omniboxFocus.unfocus();
    final nav = Navigator.maybeOf(context);
    if (nav != null && nav.canPop()) {
      nav.pop();
    }
  }

  bool _isHomeUrl(String raw) => isBingHomeUrl(raw);

  void _openNewTab([String url = kBrowserHomeUrl]) {
    final clean = url.trim().isEmpty ? kBrowserHomeUrl : url.trim();
    final isHome = _isHomeUrl(clean);
    final tab = _BrowserTab(
      id: 'tab_${DateTime.now().millisecondsSinceEpoch}_${++_tabSeq}',
      url: clean,
      title: isHome ? '起始页' : (Uri.tryParse(clean)?.host ?? '新标签页'),
    );
    if (isHome) {
      tab.progress = 1.0;
    }
    setState(() {
      _tabs.add(tab);
      _activeTabIndex = _tabs.length - 1;
      _syncActiveTabToScalars();
    });
    _syncOmniboxText(force: true);
    if (!_useWebView && !isHome) {
      unawaited(_loadReaderUrl(clean, pushHistory: true, targetTab: tab));
    }
  }

  void _switchToTab(int idx) {
    if (idx < 0 || idx >= _tabs.length) return;
    final target = _tabs[idx];
    setState(() {
      _activeTabIndex = idx;
      _syncActiveTabToScalars();
    });
    _syncOmniboxText(force: true);
    if (!_useWebView &&
        !_isHomeUrl(target.url) &&
        target.readerBlocks.isEmpty &&
        !target.readerLoading &&
        !target.loadError) {
      unawaited(
        _loadReaderUrl(
          target.url,
          pushHistory: target.readerHistory.isEmpty,
          targetTab: target,
        ),
      );
    }
  }

  void _closeTab(int idx) {
    if (idx < 0 || idx >= _tabs.length) return;
    if (_tabs.length <= 1) {
      _exitBrowser();
      return;
    }
    setState(() {
      _tabs.removeAt(idx);
      if (idx < _activeTabIndex) {
        _activeTabIndex -= 1;
      } else if (_activeTabIndex >= _tabs.length) {
        _activeTabIndex = _tabs.length - 1;
      }
      _activeTabIndex = _activeTabIndex.clamp(0, _tabs.length - 1);
      _syncActiveTabToScalars();
    });
    _syncOmniboxText(force: true);
  }

  void _syncActiveTabToScalars() {
    final t = _activeTab;
    if (t == null) return;
    _currentUrl = t.url;
    _title = t.title;
    _progress = t.progress;
    _loadError = t.loadError;
    _webCanGoBack = t.canGoBack;
    _webCanGoForward = t.canGoForward;
    _webCtrl = t.webCtrl;
  }

  void _showTabSwitcherSheet() {
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheet) {
          final p = CelstColors.of(ctx);
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Text('标签页（${_tabs.length}）', style: IosText.headline(color: p.label)),
                  const Spacer(),
                  GlassButton(
                    variant: GlassButtonVariant.glass,
                    onPressed: () {
                      Navigator.of(ctx).pop();
                      _openNewTab();
                    },
                    child: const Text('+ 新建'),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              ConstrainedBox(
                constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(ctx).height * 0.55),
                child: GridView.builder(
                  shrinkWrap: true,
                  gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                    crossAxisCount: 2,
                    crossAxisSpacing: 10,
                    mainAxisSpacing: 10,
                    childAspectRatio: 1.45,
                  ),
                  itemCount: _tabs.length,
                  itemBuilder: (_, idx) {
                    final tab = _tabs[idx];
                    final selected = idx == _activeTabIndex;
                    return GestureDetector(
                      onTap: () {
                        Navigator.of(ctx).pop();
                        _switchToTab(idx);
                      },
                      child: Container(
                        padding: const EdgeInsets.all(10),
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.md,
                          color: p.secondaryGroupedBg,
                          side: BorderSide(
                            color: selected ? p.accent : p.borderSubtle,
                            width: selected ? 1.8 : 0.7,
                          ),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Icon(Icons.public_rounded, size: 14, color: p.accent),
                                const SizedBox(width: 4),
                                Expanded(
                                  child: Text(
                                    tab.title,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: IosText.caption1(color: p.label)
                                        .copyWith(fontWeight: FontWeight.w600),
                                  ),
                                ),
                                GestureDetector(
                                  onTap: () {
                                    if (_tabs.length <= 1) {
                                      Navigator.of(ctx).pop();
                                    }
                                    _closeTab(idx);
                                    if (ctx.mounted && _tabs.isNotEmpty) {
                                      setSheet(() {});
                                    }
                                  },
                                  child: Icon(Icons.close_rounded, size: 16, color: p.secondaryLabel),
                                ),
                              ],
                            ),
                            const Spacer(),
                            Text(
                              _displayUrl(tab.url),
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: IosText.caption2(color: p.secondaryLabel),
                            ),
                          ],
                        ),
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
          );
        },
      ),
    );
  }

  bool get _isWeb => widget.isWebOverride ?? kIsWeb;

  bool get _useWebView => widget.useWebViewOverride ?? isNativeWebViewSupported;

  bool get _isLoading =>
      _readerLoading || (_progress > 0.0 && _progress < 1.0);

  bool get _canGoBack =>
      _useWebView ? _webCanGoBack : _readerHistoryIndex > 0;

  bool get _canGoForward => _useWebView
      ? _webCanGoForward
      : (_readerHistoryIndex >= 0 &&
          _readerHistoryIndex < _readerHistory.length - 1);

  bool get _isSecureUrl =>
      _currentUrl.trim().toLowerCase().startsWith('https://');

  BrowserDownloadItem? get _activeOrBannerDownload {
    final id = _bannerDownloadId;
    if (id != null) {
      for (final item in _downloads) {
        if (item.id == id) return item;
      }
    }
    return null;
  }

  BrowserDownloadItem? get _primaryActiveDownload {
    for (final item in _downloads) {
      if (item.isActive) return item;
    }
    return null;
  }

  void _handleOnlineAssessmentUrl(String rawUrl) {
    if (_returnedToApp || !mounted) return;
    _returnedToApp = true;
    returnToAppFromOnlineAssessment(
      context,
      rawUrl,
      onReturnToApp: widget.onReturnToApp,
    );
  }

  Future<void> _redirectToExternalBrowserAndExit() async {
    if (_exiting || !mounted) return;
    var opened = false;
    try {
      opened = await (widget.externalUrlOpener ?? openExternalUrl)(_currentUrl);
    } catch (_) {
      opened = false;
    }
    if (!opened) {
      try {
        await Clipboard.setData(ClipboardData(text: _currentUrl));
      } catch (_) {}
      if (mounted) {
        CelstToast.show(context, '已复制链接，请在浏览器中打开：$_currentUrl');
      }
    }
    _exitBrowser();
  }

  @override
  void initState() {
    super.initState();
    _currentUrl = widget.initialUrl.trim().isNotEmpty
        ? widget.initialUrl.trim()
        : kBrowserHomeUrl;
    final isHome = _isHomeUrl(_currentUrl);
    _title = (widget.initialTitle ?? '').trim().isNotEmpty
        ? widget.initialTitle!.trim()
        : (isHome ? '起始页' : (Uri.tryParse(_currentUrl)?.host ?? '新标签页'));
    final initialTab = _BrowserTab(
      id: 'tab_${DateTime.now().millisecondsSinceEpoch}_${++_tabSeq}',
      url: _currentUrl,
      title: _title,
    );
    if (isHome) {
      initialTab.progress = 1.0;
      _progress = 1.0;
    }
    _tabs.add(initialTab);
    _activeTabIndex = 0;
    _omniboxController = TextEditingController(text: _displayUrl(_currentUrl));
    _omniboxFocus.addListener(_handleOmniboxFocusChanged);
    _homeSearchFocus.addListener(_handleHomeSearchFocusChanged);
    InAppBrowserStore.instance.addListener(_handleBrowserStoreChanged);
    unawaited(InAppBrowserStore.instance.ensureLoaded());

    if (isOnlineAssessmentUrl(_currentUrl)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _handleOnlineAssessmentUrl(_currentUrl);
      });
      return;
    }
    if (_isWeb) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        unawaited(_redirectToExternalBrowserAndExit());
      });
      return;
    }
    if (!_useWebView && !isHome) {
      _loadReaderUrl(_currentUrl, pushHistory: true);
    }
  }

  @override
  void dispose() {
    _omniboxFocus.removeListener(_handleOmniboxFocusChanged);
    _omniboxFocus.dispose();
    _omniboxController.dispose();
    _homeSearchFocus.removeListener(_handleHomeSearchFocusChanged);
    _homeSearchFocus.dispose();
    _homeSearchController.dispose();
    InAppBrowserStore.instance.removeListener(_handleBrowserStoreChanged);
    for (final token in _cancelTokens.values) {
      token.cancel();
    }
    _cancelTokens.clear();
    _downloadsVersion.dispose();
    super.dispose();
  }

  void _handleBrowserStoreChanged() {
    if (mounted) setState(() {});
  }

  void _handleHomeSearchFocusChanged() {
    if (mounted) setState(() {});
  }

  void _submitHomeSearch(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty) {
      _homeSearchFocus.requestFocus();
      return;
    }
    _homeSearchController.clear();
    _homeSearchFocus.unfocus();
    _submitOmnibox(trimmed);
  }

  void _goHome() {
    _omniboxFocus.unfocus();
    _homeSearchFocus.unfocus();
    unawaited(_navigateTo(kBrowserHomeUrl));
  }

  String _displayUrl(String raw) {
    final clean = raw.trim();
    if (_isHomeUrl(clean)) return '';
    final uri = Uri.tryParse(clean);
    if (uri == null || uri.host.isEmpty) return clean;
    final path = uri.path == '/' ? '' : uri.path;
    final query = uri.hasQuery ? '?${uri.query}' : '';
    return '${uri.host}$path$query';
  }

  void _syncOmniboxText({bool force = false}) {
    if (_omniboxEditing && !force) return;
    final nextText = _omniboxEditing
        ? (_isHomeUrl(_currentUrl) ? '' : _currentUrl)
        : _displayUrl(_currentUrl);
    if (_omniboxController.text != nextText) {
      _omniboxController.text = nextText;
    }
  }

  void _handleOmniboxFocusChanged() {
    if (!mounted) return;
    final focused = _omniboxFocus.hasFocus;
    setState(() {
      _omniboxEditing = focused;
      if (focused) {
        _omniboxController.text = _isHomeUrl(_currentUrl) ? '' : _currentUrl;
        _omniboxController.selection = TextSelection(
          baseOffset: 0,
          extentOffset: _omniboxController.text.length,
        );
      } else {
        _omniboxController.text = _displayUrl(_currentUrl);
      }
    });
  }

  void _submitOmnibox(String rawInput) {
    final normalized = normalizeBrowserInputUrl(
      rawInput,
      engine: InAppBrowserStore.instance.searchEngine,
    );
    _omniboxFocus.unfocus();
    if (normalized.isEmpty) return;
    unawaited(_navigateTo(normalized));
  }

  Future<void> _navigateTo(String targetUrl) async {
    final clean = targetUrl.trim();
    if (clean.isEmpty) return;
    if (isOnlineAssessmentUrl(clean)) {
      _handleOnlineAssessmentUrl(clean);
      return;
    }
    if (isLikelyDownloadUrl(clean)) {
      unawaited(
        _startDownload(
          BrowserDownloadRequest(url: clean, referer: _currentUrl),
        ),
      );
      return;
    }
    if (_isHomeUrl(clean)) {
      final tab = _activeTab;
      if (tab != null) {
        tab.url = clean;
        tab.title = '起始页';
        tab.webCtrl = null;
        tab.loadError = false;
        tab.progress = 1.0;
        tab.canGoBack = false;
        tab.canGoForward = false;
        tab.readerBlocks = const [];
        tab.readerLoading = false;
      }
      setState(() {
        _currentUrl = clean;
        _title = '起始页';
        _webCtrl = null;
        _loadError = false;
        _progress = 1.0;
        _webCanGoBack = false;
        _webCanGoForward = false;
      });
      _syncOmniboxText(force: true);
      return;
    }
    if (_useWebView) {
      final tab = _activeTab;
      final ctrl = tab?.webCtrl ?? _webCtrl;
      if (_loadError || ctrl == null) {
        if (tab != null) {
          tab.webCtrl = null;
          tab.url = clean;
          tab.loadError = false;
          tab.progress = 0.25;
        }
        setState(() {
          _webCtrl = null;
          _currentUrl = clean;
          _loadError = false;
          _progress = 0.25;
        });
        _syncOmniboxText(force: true);
        return;
      }
      if (tab != null) {
        tab.url = clean;
        tab.loadError = false;
        tab.progress = 0.25;
      }
      setState(() {
        _currentUrl = clean;
        _loadError = false;
        _progress = 0.25;
      });
      _syncOmniboxText(force: true);
      try {
        await ctrl.loadUrl(clean);
      } catch (_) {
        if (mounted) {
          if (tab != null) tab.progress = 1.0;
          if (identical(tab, _activeTab)) {
            setState(() => _progress = 1.0);
          }
        }
      }
    } else {
      await _loadReaderUrl(clean, pushHistory: true);
    }
  }

  void _upsertDownload(BrowserDownloadItem next) {
    final idx = _downloads.indexWhere((d) => d.id == next.id);
    if (idx >= 0) {
      _downloads[idx] = next;
    } else {
      _downloads.insert(0, next);
    }
    _downloadsVersion.value += 1;
  }

  BrowserDownloadItem? _findDownload(String id) {
    for (final d in _downloads) {
      if (d.id == id) return d;
    }
    return null;
  }

  Future<void> _startDownload(BrowserDownloadRequest request) async {
    final clean = request.url.trim();
    if (clean.isEmpty) return;
    if (isOnlineAssessmentUrl(clean)) {
      _handleOnlineAssessmentUrl(clean);
      return;
    }
    _downloadSeq += 1;
    final id = 'dl-$_downloadSeq';
    final initialName = resolveDownloadFilename(
      url: clean,
      suggestedFilename: request.suggestedFilename,
      contentType: request.mimeType,
    );
    final token = BrowserDownloadCancellationToken();
    _cancelTokens[id] = token;
    final item = BrowserDownloadItem(
      id: id,
      url: clean,
      filename: initialName,
      status: BrowserDownloadStatus.downloading,
      startedAt: DateTime.now(),
    );
    if (mounted) {
      setState(() {
        _upsertDownload(item);
        _bannerDownloadId = id;
      });
    } else {
      return;
    }

    final result = await executeBrowserDownload(
      request: request,
      cancelToken: token,
      httpClient: widget.httpClient,
      downloadDirectoryOverride: widget.downloadDirectoryOverride,
      onProgress: (received, total, name) {
        if (!mounted) return;
        final current = _findDownload(id);
        if (current == null || !current.isActive) return;
        setState(() {
          _upsertDownload(
            current.copyWith(
              filename: name,
              receivedBytes: received,
              totalBytes: total,
              clearTotalBytes: total == null,
              status: BrowserDownloadStatus.downloading,
            ),
          );
        });
      },
    );

    _cancelTokens.remove(id);
    if (!mounted) return;
    final current = _findDownload(id) ?? item;
    setState(() {
      _upsertDownload(
        current.copyWith(
          filename: result.filename,
          status: result.status,
          receivedBytes: result.receivedBytes,
          totalBytes: result.totalBytes,
          savedPath: result.savedPath,
          message: result.message,
        ),
      );
      _bannerDownloadId = id;
    });
  }

  Future<void> _saveStreamedDownload({
    required http.StreamedResponse response,
    required String url,
  }) async {
    _downloadSeq += 1;
    final id = 'dl-$_downloadSeq';
    final contentDisposition =
        _lookupHeaderCaseInsensitive(response.headers, 'content-disposition');
    final contentType =
        _lookupHeaderCaseInsensitive(response.headers, 'content-type');
    final initialFilename = resolveDownloadFilename(
      url: url,
      contentDisposition: contentDisposition,
      contentType: contentType,
    );
    final totalBytes =
        (response.contentLength != null && response.contentLength! > 0)
            ? response.contentLength
            : null;
    final token = BrowserDownloadCancellationToken();
    _cancelTokens[id] = token;
    final started = BrowserDownloadItem(
      id: id,
      url: url,
      filename: initialFilename,
      status: BrowserDownloadStatus.downloading,
      totalBytes: totalBytes,
      startedAt: DateTime.now(),
    );
    final tab = _activeTab;
    if (mounted) {
      setState(() {
        _upsertDownload(started);
        _bannerDownloadId = id;
        tab?.readerLoading = false;
        tab?.progress = 1.0;
        if (identical(tab, _activeTab)) {
          _progress = 1.0;
        }
      });
    } else {
      return;
    }

    final result = await saveStreamedBrowserDownload(
      response: response,
      url: url,
      cancelToken: token,
      downloadDirectoryOverride: widget.downloadDirectoryOverride,
      onProgress: (received, total, name) {
        if (!mounted) return;
        final current = _findDownload(id);
        if (current == null || !current.isActive) return;
        setState(() {
          _upsertDownload(
            current.copyWith(
              filename: name,
              receivedBytes: received,
              totalBytes: total,
              clearTotalBytes: total == null,
              status: BrowserDownloadStatus.downloading,
            ),
          );
        });
      },
    );

    _cancelTokens.remove(id);
    if (!mounted) return;
    final cur = _findDownload(id) ?? started;
    setState(() {
      _upsertDownload(
        cur.copyWith(
          filename: result.filename,
          status: result.status,
          receivedBytes: result.receivedBytes,
          totalBytes: result.totalBytes,
          savedPath: result.savedPath,
          message: result.message,
        ),
      );
      _bannerDownloadId = id;
    });
  }

  void _pauseDownload(String id) {
    _cancelTokens[id]?.pause();
    final cur = _findDownload(id);
    if (cur != null && cur.isActive) {
      setState(() {
        _upsertDownload(
          cur.copyWith(status: BrowserDownloadStatus.paused, message: '已暂停下载'),
        );
      });
    }
  }

  void _resumeDownload(BrowserDownloadItem item) {
    unawaited(
      _startDownload(
        BrowserDownloadRequest(
          url: item.url,
          suggestedFilename: item.filename,
          referer: _currentUrl,
        ),
      ),
    );
  }

  Future<void> _confirmDeleteDownloadFile(BrowserDownloadItem item) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return CelstAlertDialog(
          title: Text('删除源文件', style: IosText.headline(color: p.label)),
          content: Text('确定要删除「${item.filename}」的本地源文件吗？'),
          actions: [
            CelstAlertAction(
              label: const Text('取消'),
              onPressed: () => Navigator.of(ctx).pop(false),
            ),
            CelstAlertAction(
              label: const Text('删除'),
              isDestructive: true,
              onPressed: () => Navigator.of(ctx).pop(true),
            ),
          ],
        );
      },
    );
    if (confirmed != true || !mounted) return;
    _cancelTokens.remove(item.id)?.cancel();
    await deleteDownloadedFile(item.savedPath);
    if (!mounted) return;
    setState(() {
      _downloads.removeWhere((d) => d.id == item.id);
      if (_bannerDownloadId == item.id) _bannerDownloadId = null;
      _downloadsVersion.value += 1;
    });
    CelstToast.show(context, '已删除文件');
  }

  void _cancelDownload(String id) {
    _cancelTokens[id]?.cancel();
    final cur = _findDownload(id);
    if (cur?.savedPath != null) {
      unawaited(deleteDownloadedFile('${cur!.savedPath}.part'));
    }
  }

  void _retryDownload(BrowserDownloadItem item) {
    unawaited(
      _startDownload(
        BrowserDownloadRequest(
          url: item.url,
          suggestedFilename: item.filename,
          referer: _currentUrl,
        ),
      ),
    );
  }

  Future<void> _openSavedFileLocation(BrowserDownloadItem item) async {
    final path = item.savedPath;
    if (path == null || path.isEmpty) return;
    final ok = await revealDownloadedFile(path);
    if (!mounted) return;
    if (!ok) {
      final display = path.startsWith('content://')
          ? '系统下载目录（${item.filename}）'
          : path;
      CelstToast.show(context, '文件已保存至：$display');
    }
  }

  Future<void> _loadReaderUrl(
    String url, {
    bool pushHistory = true,
    _BrowserTab? targetTab,
  }) async {
    if (isOnlineAssessmentUrl(url)) {
      _handleOnlineAssessmentUrl(url);
      return;
    }
    if (isLikelyDownloadUrl(url)) {
      unawaited(
        _startDownload(
          BrowserDownloadRequest(url: url, referer: _currentUrl),
        ),
      );
      return;
    }
    final uri = Uri.tryParse(url);
    if (uri == null || !uri.hasScheme) return;
    final tab = targetTab ?? _activeTab;
    if (mounted) {
      setState(() {
        tab?.url = url;
        tab?.readerLoading = true;
        tab?.loadError = false;
        tab?.progress = 0.25;
        if (identical(tab, _activeTab)) {
          _currentUrl = url;
          _loadError = false;
          _progress = 0.25;
        }
      });
      if (identical(tab, _activeTab)) {
        _syncOmniboxText(force: true);
      }
    }

    final ownsClient = widget.httpClient == null;
    final client = widget.httpClient ?? http.Client();
    try {
      final req = http.Request('GET', uri);
      req.headers['Accept'] = 'text/html,text/plain,*/*';
      final streamed =
          await client.send(req).timeout(const Duration(seconds: 15));
      if (!mounted || _returnedToApp) return;

      final effectiveUrl = streamed.request?.url.toString() ?? url;
      if (isOnlineAssessmentUrl(effectiveUrl)) {
        _handleOnlineAssessmentUrl(effectiveUrl);
        return;
      }
      if (streamed.statusCode >= 300 && streamed.statusCode < 400) {
        final locHeader =
            _lookupHeaderCaseInsensitive(streamed.headers, 'location')?.trim();
        if (locHeader != null && locHeader.isNotEmpty) {
          final resolvedLoc = uri.resolve(locHeader).toString();
          if (isOnlineAssessmentUrl(resolvedLoc)) {
            _handleOnlineAssessmentUrl(resolvedLoc);
            return;
          }
          if (isLikelyDownloadUrl(resolvedLoc)) {
            setState(() {
              tab?.readerLoading = false;
              tab?.progress = 1.0;
              if (identical(tab, _activeTab)) {
                _progress = 1.0;
              }
            });
            unawaited(
              _startDownload(
                BrowserDownloadRequest(url: resolvedLoc, referer: url),
              ),
            );
            return;
          }
        }
      }

      if (streamed.statusCode >= 200 && streamed.statusCode < 400) {
        if (isDownloadHttpResponse(streamed.headers, effectiveUrl)) {
          await _saveStreamedDownload(response: streamed, url: effectiveUrl);
          return;
        }
        final bytes = await streamed.stream.toBytes();
        if (!mounted || _returnedToApp) return;
        final raw = utf8.decode(bytes, allowMalformed: true);
        final effectiveUri = Uri.tryParse(effectiveUrl) ?? uri;
        final metaRefreshUrl = _extractMetaRefreshUrl(raw, effectiveUri);
        if (metaRefreshUrl != null && isOnlineAssessmentUrl(metaRefreshUrl)) {
          _handleOnlineAssessmentUrl(metaRefreshUrl);
          return;
        }
        final parsed = _parseHtmlToBlocks(raw, effectiveUri);
        final nextTitle =
            parsed.title.isNotEmpty ? parsed.title : effectiveUri.host;
        await GlyphGuard.ensure(
          '$nextTitle ${parsed.blocks.take(40).map((b) => b.text).join(' ')}',
        );
        if (!mounted || _returnedToApp) return;
        setState(() {
          if (tab != null) {
            tab.title = nextTitle;
            tab.url = url;
            tab.readerBlocks = parsed.blocks;
            tab.readerLoading = false;
            tab.progress = 1.0;
            if (pushHistory) {
              if (tab.readerHistoryIndex < tab.readerHistory.length - 1) {
                tab.readerHistory.removeRange(
                  tab.readerHistoryIndex + 1,
                  tab.readerHistory.length,
                );
              }
              tab.readerHistory.add(url);
              tab.readerHistoryIndex = tab.readerHistory.length - 1;
            }
          }
          if (identical(tab, _activeTab)) {
            _title = nextTitle;
            _currentUrl = url;
            _progress = 1.0;
          }
        });
      } else {
        setState(() {
          tab?.readerLoading = false;
          tab?.loadError = true;
          tab?.progress = 1.0;
          if (identical(tab, _activeTab)) {
            _loadError = true;
            _progress = 1.0;
          }
        });
      }
    } catch (_) {
      if (!mounted || _returnedToApp) return;
      setState(() {
        tab?.readerLoading = false;
        tab?.loadError = true;
        tab?.progress = 1.0;
        if (identical(tab, _activeTab)) {
          _loadError = true;
          _progress = 1.0;
        }
      });
    } finally {
      if (ownsClient) {
        client.close();
      }
    }
  }

  Future<void> _goBack() async {
    if (_exiting || _handlingBack || !mounted) return;
    if (ModalRoute.of(context)?.isCurrent == false) return;
    _handlingBack = true;
    try {
      if (_omniboxFocus.hasFocus) {
        _omniboxFocus.unfocus();
        return;
      }
      // On Bing homepage, always close the current tab or exit back to the app
      // instead of ping-ponging into redirect or prior history entries.
      if (isBingHomeUrl(_currentUrl)) {
        if (_tabs.length > 1) {
          _closeTab(_activeTabIndex);
        } else {
          _exitBrowser();
        }
        return;
      }
      if (_useWebView) {
        final ctrl = _activeTab?.webCtrl ?? _webCtrl;
        if (ctrl != null) {
          var canBack = false;
          try {
            canBack = await ctrl.canGoBack();
          } catch (_) {}
          if (!mounted || _exiting) return;
          if (canBack) {
            try {
              await ctrl.goBack();
            } catch (_) {}
            return;
          }
        }
      } else if (_readerHistoryIndex > 0) {
        final tab = _activeTab;
        if (tab != null) {
          tab.readerHistoryIndex -= 1;
          await _loadReaderUrl(
            tab.readerHistory[tab.readerHistoryIndex],
            pushHistory: false,
            targetTab: tab,
          );
          return;
        }
      }
      // Step back to the custom Start Page when on a non-home page with no back history.
      final tab = _activeTab;
      if (tab != null) {
        tab.url = kBrowserHomeUrl;
        tab.title = '起始页';
        tab.loadError = false;
        tab.progress = 1.0;
        tab.canGoBack = false;
        tab.canGoForward = false;
        tab.webCtrl = null;
        tab.readerBlocks = const [];
        tab.readerLoading = false;
        if (!_useWebView) {
          tab.readerHistory.clear();
          tab.readerHistoryIndex = -1;
        }
      }
      setState(() {
        _currentUrl = kBrowserHomeUrl;
        _title = '起始页';
        _loadError = false;
        _progress = 1.0;
        _webCanGoBack = false;
        _webCanGoForward = false;
        _webCtrl = null;
      });
      _syncOmniboxText(force: true);
    } finally {
      _handlingBack = false;
    }
  }

  Future<void> _goForward() async {
    if (_useWebView) {
      final ctrl = _activeTab?.webCtrl ?? _webCtrl;
      if (ctrl == null) return;
      try {
        if (await ctrl.canGoForward()) {
          await ctrl.goForward();
        }
      } catch (_) {}
    } else if (_readerHistoryIndex >= 0 &&
        _readerHistoryIndex < _readerHistory.length - 1) {
      final tab = _activeTab;
      if (tab == null) return;
      tab.readerHistoryIndex += 1;
      await _loadReaderUrl(
        tab.readerHistory[tab.readerHistoryIndex],
        pushHistory: false,
        targetTab: tab,
      );
    }
  }

  Future<void> _reload() async {
    if (_isHomeUrl(_currentUrl)) {
      unawaited(InAppBrowserStore.instance.ensureLoaded());
      setState(() {
        _loadError = false;
        _progress = 1.0;
      });
      return;
    }
    final tab = _activeTab;
    final wasError = _loadError || (tab?.loadError ?? false);
    if (_useWebView) {
      final ctrl = tab?.webCtrl ?? _webCtrl;
      if (wasError || ctrl == null) {
        if (tab != null) {
          tab.webCtrl = null;
          tab.loadError = false;
          tab.progress = 0.2;
        }
        setState(() {
          _webCtrl = null;
          _loadError = false;
          _progress = 0.2;
        });
        return;
      }
      if (tab != null) tab.progress = 0.2;
      setState(() {
        _progress = 0.2;
      });
      try {
        await ctrl.reload();
      } catch (_) {
        if (mounted) {
          if (tab != null) tab.progress = 1.0;
          if (identical(tab, _activeTab)) {
            setState(() => _progress = 1.0);
          }
        }
      }
    } else {
      await _loadReaderUrl(_currentUrl, pushHistory: false, targetTab: tab);
    }
  }

  Future<void> _copyLink([String? customUrl]) async {
    final target = (customUrl ?? _currentUrl).trim();
    if (target.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: target));
    if (!mounted) return;
    CelstToast.show(context, '已复制链接');
  }

  Future<void> _openInSystemBrowser() async {
    final opened = await openExternalUrl(_currentUrl);
    if (!mounted) return;
    if (!opened) {
      await _copyLink();
    }
  }

  Future<void> _toggleDesktopMode() async {
    final ctrl = _activeTab?.webCtrl ?? _webCtrl;
    final fn = ctrl?.setDesktopMode;
    if (fn == null) return;
    final next = !_desktopMode;
    setState(() {
      _desktopMode = next;
      _loadError = false;
      _progress = 0.2;
    });
    await fn(next);
  }

  void _showSiteInfoSheet() {
    final uri = Uri.tryParse(_currentUrl);
    final host = uri?.host.isNotEmpty == true ? uri!.host : _currentUrl;
    final secure = _isSecureUrl;
    showCelstSheet<void>(
      context: context,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return Padding(
          padding: const EdgeInsets.fromLTRB(
            IosSpacing.s16,
            0,
            IosSpacing.s16,
            IosSpacing.s20,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Container(
                    width: 40,
                    height: 40,
                    decoration: CelstShape.squircleDecoration(
                      radius: IosRadius.sm,
                      color: secure ? p.greenBg : p.orangeBg,
                    ),
                    child: Icon(
                      secure
                          ? Icons.lock_outline_rounded
                          : Icons.info_outline_rounded,
                      color: secure ? p.green : p.orange,
                      size: 20,
                    ),
                  ),
                  const SizedBox(width: IosSpacing.s12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          host,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: IosText.headline(color: p.label),
                        ),
                        Text(
                          secure ? '连接安全（HTTPS）' : '连接不安全（HTTP）',
                          style: IosText.footnote(
                            color: secure ? p.greenText : p.orangeText,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: IosSpacing.s16),
              CelstGroupedList(
                dividerIndent: IosSpacing.s16,
                children: [
                  CelstGroupedRow(
                    title: '完整网址',
                    subtitle: _currentUrl,
                    subtitleMaxLines: 2,
                    trailing: Icon(
                      Icons.copy_rounded,
                      size: 18,
                      color: p.accent,
                    ),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      unawaited(_copyLink());
                    },
                  ),
                  CelstGroupedRow(
                    title: '在系统浏览器中打开',
                    trailing: Icon(
                      Icons.open_in_new_rounded,
                      size: 18,
                      color: p.accent,
                    ),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      unawaited(_openInSystemBrowser());
                    },
                  ),
                ],
              ),
            ],
          ),
        );
      },
    );
  }

  void _showDownloadsSheet() {
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(ctx).height * 0.72,
          ),
          child: ValueListenableBuilder<int>(
            valueListenable: _downloadsVersion,
            builder: (context, _, __) {
              return Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(
                      IosSpacing.s16,
                      IosSpacing.s4,
                      IosSpacing.s8,
                      IosSpacing.s8,
                    ),
                    child: Row(
                      children: [
                        Icon(Icons.download_rounded, color: p.label, size: 22),
                        const SizedBox(width: IosSpacing.s8),
                        Expanded(
                          child: Text(
                            '下载记录',
                            style: IosText.headline(color: p.label),
                          ),
                        ),
                        if (_downloads.any((d) => !d.isActive))
                          TextButton(
                            onPressed: () {
                              setState(() {
                                _downloads.removeWhere((d) => !d.isActive);
                                if (_bannerDownloadId != null &&
                                    _findDownload(_bannerDownloadId!) == null) {
                                  _bannerDownloadId = null;
                                }
                                _downloadsVersion.value += 1;
                              });
                            },
                            child: Text(
                              '清除已完成',
                              style: IosText.subheadline(color: p.accent),
                            ),
                          ),
                      ],
                    ),
                  ),
                  Divider(height: 0.5, thickness: 0.5, color: p.separator),
                  if (_downloads.isEmpty)
                    Padding(
                      padding: const EdgeInsets.all(IosSpacing.s32),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.download_done_rounded,
                            size: 40,
                            color: p.tertiaryLabel,
                          ),
                          const SizedBox(height: IosSpacing.s12),
                          Text(
                            '暂无下载内容',
                            style: IosText.subheadline(
                              color: p.secondaryLabel,
                            ),
                          ),
                        ],
                      ),
                    )
                  else
                    Flexible(
                      child: ListView.separated(
                        shrinkWrap: true,
                        padding: const EdgeInsets.symmetric(
                          horizontal: IosSpacing.s16,
                          vertical: IosSpacing.s12,
                        ),
                        itemCount: _downloads.length,
                        separatorBuilder: (_, __) =>
                            const SizedBox(height: IosSpacing.s8),
                        itemBuilder: (context, idx) {
                          final item = _downloads[idx];
                          return _buildDownloadRow(ctx, p, item);
                        },
                      ),
                    ),
                ],
              );
            },
          ),
        );
      },
    );
  }

  Widget _buildDownloadRow(
    BuildContext sheetContext,
    CelstPalette p,
    BrowserDownloadItem item,
  ) {
    final IconData statusIcon;
    final Color statusColor;
    switch (item.status) {
      case BrowserDownloadStatus.pending:
      case BrowserDownloadStatus.downloading:
        statusIcon = Icons.downloading_rounded;
        statusColor = p.accent;
      case BrowserDownloadStatus.paused:
        statusIcon = Icons.pause_circle_rounded;
        statusColor = p.orange;
      case BrowserDownloadStatus.handedOff:
        statusIcon = Icons.open_in_new_rounded;
        statusColor = p.accent;
      case BrowserDownloadStatus.completed:
        statusIcon = Icons.check_circle_rounded;
        statusColor = p.green;
      case BrowserDownloadStatus.failed:
        statusIcon = Icons.error_outline_rounded;
        statusColor = p.red;
      case BrowserDownloadStatus.cancelled:
        statusIcon = Icons.cancel_outlined;
        statusColor = p.secondaryLabel;
    }

    return Container(
      padding: const EdgeInsets.all(IosSpacing.s12),
      decoration: CelstShape.squircleDecoration(
        radius: IosRadius.md,
        color: p.secondaryGroupedBg,
        side: BorderSide(color: p.borderSubtle, width: 0.6),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(statusIcon, size: 22, color: statusColor),
              const SizedBox(width: IosSpacing.s12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.filename,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.subheadline(color: p.label)
                          .copyWith(fontWeight: FontWeight.w600),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      _downloadSubtitle(item),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: IosText.caption1(color: p.secondaryLabel).copyWith(
                        fontFeatures: IosText.tabular,
                      ),
                    ),
                  ],
                ),
              ),
              if (item.isActive) ...[
                IconButton(
                  tooltip: '暂停下载',
                  icon: Icon(Icons.pause_rounded, size: 18, color: p.accent),
                  onPressed: () => _pauseDownload(item.id),
                ),
                IconButton(
                  tooltip: '取消下载',
                  icon: Icon(Icons.close_rounded, size: 18, color: p.red),
                  onPressed: () => _cancelDownload(item.id),
                ),
              ] else if (item.isPaused) ...[
                IconButton(
                  tooltip: '继续下载',
                  icon: Icon(Icons.play_arrow_rounded, size: 18, color: p.accent),
                  onPressed: () => _resumeDownload(item),
                ),
                IconButton(
                  tooltip: '取消下载',
                  icon: Icon(Icons.close_rounded, size: 18, color: p.red),
                  onPressed: () => _cancelDownload(item.id),
                ),
              ] else if (item.status == BrowserDownloadStatus.failed ||
                  item.status == BrowserDownloadStatus.cancelled)
                IconButton(
                  tooltip: '重试',
                  icon: Icon(Icons.refresh_rounded, size: 18, color: p.accent),
                  onPressed: () => _retryDownload(item),
                )
              else if (item.savedPath != null && item.savedPath!.isNotEmpty) ...[
                IconButton(
                  tooltip: '打开文件夹',
                  icon: Icon(
                    Icons.folder_open_rounded,
                    size: 18,
                    color: p.accent,
                  ),
                  onPressed: () {
                    Navigator.of(sheetContext).pop();
                    unawaited(_openSavedFileLocation(item));
                  },
                ),
                IconButton(
                  tooltip: '删除源文件',
                  icon: Icon(
                    Icons.delete_outline_rounded,
                    size: 18,
                    color: p.redText,
                  ),
                  onPressed: () => unawaited(_confirmDeleteDownloadFile(item)),
                ),
              ],
              IconButton(
                tooltip: '复制下载链接',
                icon: Icon(
                  Icons.link_rounded,
                  size: 18,
                  color: p.secondaryLabel,
                ),
                onPressed: () => unawaited(_copyLink(item.url)),
              ),
            ],
          ),
          if (item.isActive) ...[
            const SizedBox(height: IosSpacing.s8),
            ClipRRect(
              borderRadius: BorderRadius.circular(IosRadius.capsule),
              child: LinearProgressIndicator(
                value: item.progress,
                minHeight: 3,
                color: p.accent,
                backgroundColor: p.tertiaryFill,
              ),
            ),
          ],
        ],
      ),
    );
  }

  String _downloadSubtitle(BrowserDownloadItem item) {
    switch (item.status) {
      case BrowserDownloadStatus.pending:
        return '准备下载...';
      case BrowserDownloadStatus.paused:
        return '已暂停';
      case BrowserDownloadStatus.downloading:
        final rec = formatByteSize(item.receivedBytes);
        final total = item.totalBytes;
        if (total != null && total > 0) {
          final pct = ((item.receivedBytes / total) * 100).clamp(0, 100).round();
          return '$rec / ${formatByteSize(total)} ($pct%)';
        }
        return '已下载 $rec';
      case BrowserDownloadStatus.handedOff:
        return item.message ?? '已交由系统下载';
      case BrowserDownloadStatus.completed:
        final size = item.receivedBytes > 0
            ? ' · ${formatByteSize(item.receivedBytes)}'
            : '';
        return '${item.message ?? '下载完成'}$size';
      case BrowserDownloadStatus.failed:
        return item.message ?? '下载失败';
      case BrowserDownloadStatus.cancelled:
        return '已取消';
    }
  }

  void _showSearchEngineSheet() {
    final currentEngine = InAppBrowserStore.instance.searchEngine;
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(ctx).height * 0.75,
          ),
          child: SingleChildScrollView(
            physics: const BouncingScrollPhysics(),
            child: Padding(
              padding: const EdgeInsets.fromLTRB(
                IosSpacing.s16,
                0,
                IosSpacing.s16,
                IosSpacing.s20,
              ),
              child: CelstGroupedList(
                dividerIndent: 20,
                children: [
                  for (final engine in BrowserSearchEngine.values)
                    CelstGroupedRow(
                      key: Key('browser-engine-option-${engine.id}'),
                      title: engine.label,
                      trailing: engine == currentEngine
                          ? Icon(
                              Icons.check_rounded,
                              size: 18,
                              color: p.accent,
                            )
                          : null,
                      onTap: () {
                        Navigator.of(ctx).pop();
                        unawaited(
                          InAppBrowserStore.instance.setSearchEngine(engine),
                        );
                        final activeQuery = extractSearchQueryFromUrl(_currentUrl);
                        if (activeQuery != null) {
                          unawaited(
                            _navigateTo(
                              buildBrowserSearchUrl(
                                activeQuery,
                                engine: engine,
                              ),
                            ),
                          );
                        }
                      },
                    ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }

  void _showMoreMenuSheet() {
    final canToggleDesktop =
        _useWebView && (_activeTab?.webCtrl ?? _webCtrl)?.setDesktopMode != null;
    showCelstSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) {
        final p = CelstColors.of(ctx);
        return ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(ctx).height * 0.85,
          ),
          child: SingleChildScrollView(
            physics: const BouncingScrollPhysics(),
            child: Padding(
              padding: const EdgeInsets.fromLTRB(
                IosSpacing.s16,
                0,
                IosSpacing.s16,
                IosSpacing.s20,
              ),
              child: CelstGroupedList(
            dividerIndent: 58,
            children: [
              if (!_isHomeUrl(_currentUrl))
                CelstGroupedRow(
                  icon: Icons.home_rounded,
                  iconBg: p.accent,
                  title: '返回起始页',
                  onTap: () {
                    Navigator.of(ctx).pop();
                    _goHome();
                  },
                ),
              CelstGroupedRow(
                icon: Icons.refresh_rounded,
                iconBg: p.accent,
                title: '重新加载',
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_reload());
                },
              ),
              CelstGroupedRow(
                icon: Icons.travel_explore_rounded,
                iconBg: p.accent,
                title: '搜索引擎',
                trailing: Text(
                  InAppBrowserStore.instance.searchEngine.label,
                  style: IosText.subheadline(color: p.secondaryLabel),
                ),
                showChevron: true,
                onTap: () {
                  Navigator.of(ctx).pop();
                  _showSearchEngineSheet();
                },
              ),
              CelstGroupedRow(
                icon: Icons.download_rounded,
                iconBg: p.indigo,
                title: '下载内容',
                subtitle: _downloads.isEmpty ? null : '共 ${_downloads.length} 项',
                showChevron: true,
                onTap: () {
                  Navigator.of(ctx).pop();
                  _showDownloadsSheet();
                },
              ),
              CelstGroupedRow(
                icon: Icons.link_rounded,
                iconBg: p.teal,
                title: '复制链接',
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_copyLink());
                },
              ),
              CelstGroupedRow(
                icon: Icons.open_in_new_rounded,
                iconBg: p.green,
                title: '在系统浏览器中打开',
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_openInSystemBrowser());
                },
              ),
              if (canToggleDesktop)
                CelstGroupedRow(
                  icon: Icons.desktop_windows_rounded,
                  iconBg: p.purple,
                  title: _desktopMode ? '切换为移动版网站' : '切换为桌面版网站',
                  onTap: () {
                    Navigator.of(ctx).pop();
                    unawaited(_toggleDesktopMode());
                  },
                ),
              CelstGroupedRow(
                icon: _isSecureUrl
                    ? Icons.lock_outline_rounded
                    : Icons.info_outline_rounded,
                iconBg: _isSecureUrl ? p.green : p.orange,
                title: '网站信息',
                subtitle: _isSecureUrl ? 'HTTPS 安全连接' : 'HTTP 未加密连接',
                showChevron: true,
                onTap: () {
                  Navigator.of(ctx).pop();
                  _showSiteInfoSheet();
                },
              ),
            ],
          ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildOmnibox(CelstPalette p, {required bool compact}) {
    final borderColor = _omniboxFocus.hasFocus ? p.accent : p.borderSubtle;
    final bgColor = _omniboxFocus.hasFocus ? p.secondaryGroupedBg : p.tertiaryFill;
    return AnimatedContainer(
      duration: const Duration(milliseconds: 140),
      height: 36,
      decoration: BoxDecoration(
        color: bgColor,
        borderRadius: BorderRadius.circular(IosRadius.capsule),
        border: Border.all(
          color: borderColor,
          width: _omniboxFocus.hasFocus ? 1.8 : 0.6,
        ),
      ),
      child: Row(
        children: [
          Tooltip(
            message: '网站信息',
            child: InkWell(
              borderRadius: BorderRadius.circular(IosRadius.capsule),
              onTap: _showSiteInfoSheet,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 10),
                child: Icon(
                  _isSecureUrl
                      ? Icons.lock_outline_rounded
                      : Icons.info_outline_rounded,
                  size: 16,
                  color: _isSecureUrl ? p.secondaryLabel : p.orange,
                ),
              ),
            ),
          ),
          Expanded(
            child: TextField(
              key: const Key('chrome-omnibox-input'),
              controller: _omniboxController,
              focusNode: _omniboxFocus,
              textInputAction: TextInputAction.go,
              keyboardType: TextInputType.url,
              autocorrect: false,
              enableSuggestions: false,
              style: IosText.subheadline(color: p.label).copyWith(fontSize: 13.5),
              decoration: InputDecoration(
                border: InputBorder.none,
                isDense: true,
                contentPadding: const EdgeInsets.symmetric(vertical: 8),
                hintText: '搜索或输入网址',
                hintStyle: IosText.subheadline(color: p.tertiaryLabel)
                    .copyWith(fontSize: 13.5),
              ),
              onSubmitted: _submitOmnibox,
            ),
          ),
          if (_omniboxEditing)
            IconButton(
              tooltip: '清除',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
              icon: Icon(
                Icons.close_rounded,
                size: 16,
                color: p.secondaryLabel,
              ),
              onPressed: () {
                _omniboxController.clear();
              },
            )
          else if (compact)
            IconButton(
              tooltip: '刷新',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
              icon: Icon(
                _isLoading ? Icons.close_rounded : Icons.refresh_rounded,
                size: 17,
                color: p.secondaryLabel,
              ),
              onPressed: _reload,
            )
          else
            IconButton(
              tooltip: '复制链接',
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
              icon: Icon(
                Icons.link_rounded,
                size: 17,
                color: p.secondaryLabel,
              ),
              onPressed: () => unawaited(_copyLink()),
            ),
        ],
      ),
    );
  }

  Widget _buildDownloadsButton(CelstPalette p) {
    final active = _primaryActiveDownload;
    final hasItems = _downloads.isNotEmpty;
    return IconButton(
      key: const Key('chrome-downloads-button'),
      tooltip: '下载内容',
      onPressed: _showDownloadsSheet,
      icon: SizedBox(
        width: 24,
        height: 24,
        child: Stack(
          alignment: Alignment.center,
          clipBehavior: Clip.none,
          children: [
            if (active != null)
              SizedBox(
                width: 22,
                height: 22,
                child: CircularProgressIndicator(
                  value: active.progress,
                  strokeWidth: 2,
                  color: p.accent,
                  backgroundColor: p.fill,
                ),
              ),
            Icon(
              Icons.download_rounded,
              size: active != null ? 14 : 20,
              color: active != null ? p.accent : p.label,
            ),
            if (active == null && hasItems)
              Positioned(
                right: -1,
                top: -1,
                child: Container(
                  width: 7,
                  height: 7,
                  decoration: BoxDecoration(
                    color: p.accent,
                    shape: BoxShape.circle,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildDesktopChromeHeader(CelstPalette p) {
    return GlassSurface(
      material: GlassMaterial.chrome,
      sheen: true,
      elevated: false,
      shape: const RoundedRectangleBorder(),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          // Chrome multi-tab strip
          Container(
            height: 44,
            padding: const EdgeInsets.fromLTRB(IosSpacing.s8, 4, IosSpacing.s8, 0),
            child: Row(
              children: [
                Flexible(
                  child: SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: [
                        for (var ti = 0; ti < _tabs.length; ti++) ...[
                          GestureDetector(
                            onTap: () => _switchToTab(ti),
                            child: ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: 220),
                              child: Container(
                                height: 40,
                                margin: const EdgeInsets.only(right: 4),
                                padding: const EdgeInsets.only(left: 12, right: 0),
                                decoration: BoxDecoration(
                                  color: ti == _activeTabIndex
                                      ? p.secondaryGroupedBg.withValues(alpha: p.isDark ? 0.78 : 0.92)
                                      : p.fill.withValues(alpha: 0.45),
                                  borderRadius: const BorderRadius.vertical(
                                    top: Radius.circular(IosRadius.sm),
                                  ),
                                  border: Border.all(
                                    color: ti == _activeTabIndex
                                        ? p.accent.withValues(alpha: 0.65)
                                        : p.borderSubtle,
                                    width: ti == _activeTabIndex ? 1.0 : 0.6,
                                  ),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    if (ti == _activeTabIndex && _isLoading)
                                      SizedBox(
                                        width: 14,
                                        height: 14,
                                        child: CircularProgressIndicator(
                                          strokeWidth: 2,
                                          color: p.accent,
                                        ),
                                      )
                                    else
                                      Icon(
                                        Icons.public_rounded,
                                        size: 14,
                                        color: ti == _activeTabIndex ? p.accent : p.secondaryLabel,
                                      ),
                                    const SizedBox(width: IosSpacing.s8),
                                    Flexible(
                                      child: Text(
                                        _tabs[ti].title,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: IosText.caption1(color: p.label).copyWith(
                                          fontWeight: FontWeight.w600,
                                        ),
                                      ),
                                    ),
                                    IconButton(
                                      tooltip: '关闭标签页',
                                      padding: EdgeInsets.zero,
                                      constraints: const BoxConstraints(minWidth: 36, minHeight: 36),
                                      icon: Icon(
                                        Icons.close_rounded,
                                        size: 14,
                                        color: p.secondaryLabel,
                                      ),
                                      onPressed: () => _closeTab(ti),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ),
                IconButton(
                  tooltip: '新建标签页',
                  constraints: const BoxConstraints(minWidth: 40, minHeight: 40),
                  icon: Icon(Icons.add_rounded, size: 20, color: p.label),
                  onPressed: () => _openNewTab(),
                ),
              ],
            ),
          ),
          // Chrome navigation + omnibox toolbar
          Container(
            height: 52,
            padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s8),
            child: Row(
              children: [
                IconButton(
                  tooltip: '返回',
                  icon: Icon(
                    Icons.arrow_back_rounded,
                    size: 20,
                    color: _canGoBack ? p.label : p.tertiaryLabel,
                  ),
                  onPressed: _goBack,
                ),
                IconButton(
                  tooltip: '前进',
                  icon: Icon(
                    Icons.arrow_forward_rounded,
                    size: 20,
                    color: _canGoForward ? p.label : p.tertiaryLabel,
                  ),
                  onPressed: _canGoForward ? _goForward : null,
                ),
                IconButton(
                  tooltip: '刷新',
                  icon: Icon(
                    _isLoading ? Icons.close_rounded : Icons.refresh_rounded,
                    size: 20,
                    color: p.label,
                  ),
                  onPressed: _reload,
                ),
                IconButton(
                  tooltip: '起始页',
                  icon: Icon(
                    Icons.home_outlined,
                    size: 20,
                    color: p.label,
                  ),
                  onPressed: _goHome,
                ),
                const SizedBox(width: IosSpacing.s4),
                Expanded(child: _buildOmnibox(p, compact: false)),
                const SizedBox(width: IosSpacing.s4),
                _buildDownloadsButton(p),
                IconButton(
                  key: const Key('chrome-more-menu-button'),
                  tooltip: '更多选项',
                  icon: Icon(Icons.more_vert_rounded, size: 20, color: p.label),
                  onPressed: _showMoreMenuSheet,
                ),
              ],
            ),
          ),
          _buildToolbarProgressLine(p),
        ],
      ),
    );
  }

  Widget _buildMobileChromeHeader(CelstPalette p) {
    return GlassSurface(
      material: GlassMaterial.chrome,
      sheen: true,
      elevated: false,
      shape: const RoundedRectangleBorder(),
      child: SafeArea(
        bottom: false,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              height: 56,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: IosSpacing.s4),
                child: Row(
                  children: [
                    IconButton(
                      key: const Key('chrome-close-button'),
                      tooltip: '关闭',
                      icon: Icon(Icons.close_rounded, color: p.label),
                      onPressed: _exitBrowser,
                    ),
                    Expanded(child: _buildOmnibox(p, compact: true)),
                    IconButton(
                      key: const Key('chrome-more-menu-button'),
                      tooltip: '更多选项',
                      icon: Icon(Icons.more_vert_rounded, color: p.label),
                      onPressed: _showMoreMenuSheet,
                    ),
                  ],
                ),
              ),
            ),
            _buildToolbarProgressLine(p),
          ],
        ),
      ),
    );
  }

  Widget _buildMobileChromeBottomBar(CelstPalette p) {
    return GlassSurface(
      material: GlassMaterial.chrome,
      sheen: false,
      elevated: false,
      shape: const RoundedRectangleBorder(),
      child: Container(
        decoration: BoxDecoration(
          border: Border(
            top: BorderSide(color: p.separator, width: 0.5),
          ),
        ),
        child: SafeArea(
          top: false,
          child: SizedBox(
            height: 50,
            child: Row(
              mainAxisAlignment: MainAxisAlignment.spaceAround,
              children: [
                IconButton(
                  tooltip: '返回',
                  icon: Icon(
                    Icons.arrow_back_rounded,
                    size: 21,
                    color: _canGoBack ? p.label : p.tertiaryLabel,
                  ),
                  onPressed: _goBack,
                ),
                IconButton(
                  tooltip: '前进',
                  icon: Icon(
                    Icons.arrow_forward_rounded,
                    size: 21,
                    color: _canGoForward ? p.label : p.tertiaryLabel,
                  ),
                  onPressed: _canGoForward ? _goForward : null,
                ),
                IconButton(
                  tooltip: '刷新',
                  icon: Icon(
                    _isLoading ? Icons.close_rounded : Icons.refresh_rounded,
                    size: 21,
                    color: p.label,
                  ),
                  onPressed: _reload,
                ),
                _buildDownloadsButton(p),
                IconButton(
                  tooltip: '标签页',
                  onPressed: _showTabSwitcherSheet,
                  icon: Container(
                    width: 22,
                    height: 22,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: p.label, width: 1.6),
                    ),
                    child: Text(
                      '${_tabs.length}',
                      style: IosText.caption2(color: p.label).copyWith(
                        fontWeight: FontWeight.w700,
                        fontFeatures: IosText.tabular,
                        height: 1.0,
                      ),
                    ),
                  ),
                ),
                IconButton(
                  tooltip: '复制链接',
                  icon: Icon(Icons.link_rounded, size: 21, color: p.label),
                  onPressed: () => unawaited(_copyLink()),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildToolbarProgressLine(CelstPalette p) {
    if (_progress > 0 && _progress < 1.0) {
      return SizedBox(
        height: 2.5,
        child: LinearProgressIndicator(
          value: _progress,
          minHeight: 2.5,
          color: p.accent,
          backgroundColor: Colors.transparent,
        ),
      );
    }
    return Divider(height: 0.5, thickness: 0.5, color: p.separator);
  }

  Widget _buildDownloadBanner(CelstPalette p, BrowserDownloadItem item) {
    final IconData icon;
    final Color iconColor;
    switch (item.status) {
      case BrowserDownloadStatus.pending:
      case BrowserDownloadStatus.downloading:
        icon = Icons.downloading_rounded;
        iconColor = p.accent;
      case BrowserDownloadStatus.paused:
        icon = Icons.pause_circle_outline_rounded;
        iconColor = p.orange;
      case BrowserDownloadStatus.handedOff:
        icon = Icons.download_rounded;
        iconColor = p.accent;
      case BrowserDownloadStatus.completed:
        icon = Icons.check_circle_rounded;
        iconColor = p.green;
      case BrowserDownloadStatus.failed:
        icon = Icons.error_outline_rounded;
        iconColor = p.red;
      case BrowserDownloadStatus.cancelled:
        icon = Icons.cancel_outlined;
        iconColor = p.secondaryLabel;
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(
        IosSpacing.s12,
        0,
        IosSpacing.s12,
        IosSpacing.s12,
      ),
      child: GlassSurface(
        key: const Key('chrome-download-banner'),
        material: GlassMaterial.thick,
        shape: CelstShape.squircle(
          IosRadius.md,
          side: BorderSide(color: p.borderSubtle, width: 0.7),
        ),
        padding: const EdgeInsets.symmetric(
          horizontal: IosSpacing.s12,
          vertical: IosSpacing.s8,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              children: [
                Icon(icon, size: 22, color: iconColor),
                const SizedBox(width: IosSpacing.s8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        item.filename,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.footnote(color: p.label).copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      Text(
                        _downloadSubtitle(item),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: IosText.caption2(color: p.secondaryLabel)
                            .copyWith(fontFeatures: IosText.tabular),
                      ),
                    ],
                  ),
                ),
                if (item.isActive)
                  GlassButton(
                    variant: GlassButtonVariant.plain,
                    onPressed: () => _cancelDownload(item.id),
                    child: Text('取消', style: IosText.footnote(color: p.red)),
                  )
                else if (item.status == BrowserDownloadStatus.failed ||
                    item.status == BrowserDownloadStatus.cancelled)
                  GlassButton(
                    variant: GlassButtonVariant.plain,
                    onPressed: () => _retryDownload(item),
                    child: Text('重试', style: IosText.footnote(color: p.accent)),
                  )
                else if (!kIsWeb &&
                    defaultTargetPlatform != TargetPlatform.iOS &&
                    item.savedPath != null &&
                    item.savedPath!.isNotEmpty)
                  GlassButton(
                    variant: GlassButtonVariant.plain,
                    onPressed: () => unawaited(_openSavedFileLocation(item)),
                    child:
                        Text('打开目录', style: IosText.footnote(color: p.accent)),
                  ),
                GlassButton(
                  variant: GlassButtonVariant.plain,
                  onPressed: _showDownloadsSheet,
                  child: Text('下载管理', style: IosText.footnote(color: p.accent)),
                ),
                IconButton(
                  tooltip: '关闭提示',
                  padding: EdgeInsets.zero,
                  constraints:
                      const BoxConstraints(minWidth: 44, minHeight: 44),
                  icon: Icon(
                    Icons.close_rounded,
                    size: 16,
                    color: p.secondaryLabel,
                  ),
                  onPressed: () => setState(() => _bannerDownloadId = null),
                ),
              ],
            ),
            if (item.isActive) ...[
              const SizedBox(height: IosSpacing.s4),
              ClipRRect(
                borderRadius: BorderRadius.circular(IosRadius.capsule),
                child: LinearProgressIndicator(
                  value: item.progress,
                  minHeight: 3,
                  color: p.accent,
                  backgroundColor: p.tertiaryFill,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildErrorView(CelstPalette p) {
    final host = Uri.tryParse(_currentUrl)?.host ?? _currentUrl;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(IosSpacing.s24),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: GlassSurface(
            backdrop: false,
            shape: CelstShape.squircle(IosRadius.lg),
            padding: const EdgeInsets.all(IosSpacing.s24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(
                  Icons.cloud_off_rounded,
                  size: 44,
                  color: p.secondaryLabel,
                ),
                const SizedBox(height: IosSpacing.s12),
                Text(
                  '无法访问此网站',
                  style: IosText.title3(color: p.label),
                ),
                const SizedBox(height: IosSpacing.s8),
                Text(
                  host,
                  textAlign: TextAlign.center,
                  style: IosText.footnote(color: p.secondaryLabel),
                ),
                const SizedBox(height: IosSpacing.s4),
                Text(
                  'ERR_CONNECTION_FAILED',
                  style: IosText.caption2(color: p.tertiaryLabel).copyWith(
                    fontFeatures: IosText.tabular,
                  ),
                ),
                const SizedBox(height: IosSpacing.s20),
                Wrap(
                  spacing: IosSpacing.s8,
                  runSpacing: IosSpacing.s8,
                  alignment: WrapAlignment.center,
                  children: [
                    GlassButton(
                      variant: GlassButtonVariant.filled,
                      onPressed: _reload,
                      child: const Text('重新加载'),
                    ),
                    GlassButton(
                      variant: GlassButtonVariant.glass,
                      onPressed: _openInSystemBrowser,
                      child: const Text('在系统浏览器中打开'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildStartPage(CelstPalette p) {
    const shortcuts = [
      (
        title: 'OpenCELST 官网',
        host: 'opencelst.cv',
        url: 'https://opencelst.cv',
        icon: Icons.language_rounded,
      ),
      (
        title: '必应词典',
        host: 'cn.bing.com/dict',
        url: 'https://cn.bing.com/dict',
        icon: Icons.translate_rounded,
      ),
      (
        title: '剑桥词典',
        host: 'dictionary.cambridge.org',
        url: 'https://dictionary.cambridge.org',
        icon: Icons.menu_book_rounded,
      ),
      (
        title: '维基百科',
        host: 'zh.wikipedia.org',
        url: 'https://zh.wikipedia.org',
        icon: Icons.public_rounded,
      ),
    ];
    final shortcutColors = [p.accent, p.teal, p.indigo, p.purple];

    return LayoutBuilder(
      builder: (context, constraints) {
        final isWide = constraints.maxWidth >= 560;
        final topGap = (constraints.maxHeight * 0.10).clamp(24.0, 88.0);
        return SingleChildScrollView(
          key: const Key('browser-start-page'),
          physics: const BouncingScrollPhysics(),
          padding: EdgeInsets.fromLTRB(
            IosSpacing.s20,
            topGap,
            IosSpacing.s20,
            IosSpacing.s32,
          ),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 620),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    // Minimalist brand hero
                    Center(
                      child: Container(
                        width: 60,
                        height: 60,
                        decoration: CelstShape.squircleDecoration(
                          radius: IosRadius.lg,
                          gradient: LinearGradient(
                            begin: Alignment.topLeft,
                            end: Alignment.bottomRight,
                            colors: [p.accent, p.teal],
                          ),
                          shadows: [
                            BoxShadow(
                              color: p.accent
                                  .withValues(alpha: p.isDark ? 0.35 : 0.24),
                              blurRadius: 22,
                              offset: const Offset(0, 8),
                            ),
                          ],
                        ),
                        child: const Icon(
                          Icons.explore_rounded,
                          size: 30,
                          color: Colors.white,
                        ),
                      ),
                    ),
                    const SizedBox(height: IosSpacing.s16),
                    Text(
                      '纯净搜索',
                      textAlign: TextAlign.center,
                      style: IosText.title2(color: p.label),
                    ),
                    const SizedBox(height: IosSpacing.s24),
                    // Hero Liquid Glass search bar
                    GlassSurface(
                      key: const Key('browser-home-search-bar'),
                      material: GlassMaterial.regular,
                      backdrop: false,
                      shape: StadiumBorder(
                        side: BorderSide(
                          color: _homeSearchFocus.hasFocus
                              ? p.accent
                              : p.borderSubtle,
                          width: _homeSearchFocus.hasFocus ? 1.5 : 0.75,
                        ),
                      ),
                      padding: const EdgeInsets.fromLTRB(16, 4, 6, 4),
                      child: SizedBox(
                        height: 46,
                        child: Row(
                          children: [
                            Icon(
                              Icons.search_rounded,
                              size: 20,
                              color: p.accent,
                            ),
                            const SizedBox(width: IosSpacing.s8),
                            Expanded(
                              child: TextField(
                                key: const Key('browser-home-search-input'),
                                controller: _homeSearchController,
                                focusNode: _homeSearchFocus,
                                textInputAction: TextInputAction.search,
                                autocorrect: false,
                                style: IosText.body(color: p.label)
                                    .copyWith(fontSize: 15.5),
                                decoration: InputDecoration(
                                  border: InputBorder.none,
                                  isDense: true,
                                  contentPadding: const EdgeInsets.symmetric(
                                    vertical: 10,
                                  ),
                                  hintText: '搜索网页或输入网址',
                                  hintStyle:
                                      IosText.body(color: p.tertiaryLabel)
                                          .copyWith(fontSize: 15.5),
                                ),
                                onSubmitted: _submitHomeSearch,
                              ),
                            ),
                            ValueListenableBuilder<TextEditingValue>(
                              valueListenable: _homeSearchController,
                              builder: (_, val, __) {
                                if (val.text.isEmpty) {
                                  return const SizedBox.shrink();
                                }
                                return IconButton(
                                  tooltip: '清除输入',
                                  padding: EdgeInsets.zero,
                                  constraints: const BoxConstraints(
                                    minWidth: 44,
                                    minHeight: 44,
                                  ),
                                  icon: Icon(
                                    Icons.close_rounded,
                                    size: 18,
                                    color: p.secondaryLabel,
                                  ),
                                  onPressed: () => _homeSearchController.clear(),
                                );
                              },
                            ),
                            PressableScale(
                              child: GestureDetector(
                                key: const Key('browser-home-search-submit'),
                                behavior: HitTestBehavior.opaque,
                                onTap: () => _submitHomeSearch(
                                  _homeSearchController.text,
                                ),
                                child: SizedBox(
                                  width: 44,
                                  height: 44,
                                  child: Center(
                                    child: Container(
                                      width: 38,
                                      height: 38,
                                      decoration: BoxDecoration(
                                        shape: BoxShape.circle,
                                        gradient: LinearGradient(
                                          begin: Alignment.topLeft,
                                          end: Alignment.bottomRight,
                                          colors: [p.accent, p.teal],
                                        ),
                                      ),
                                      child: const Icon(
                                        Icons.arrow_forward_rounded,
                                        size: 19,
                                        color: Colors.white,
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: IosSpacing.s16),
                    Center(
                      child: FittedBox(
                        fit: BoxFit.scaleDown,
                        alignment: Alignment.center,
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            for (var i = 0;
                                i < BrowserSearchEngine.values.length;
                                i++) ...[
                              if (i > 0) const SizedBox(width: 6),
                              _buildSearchEngineChip(
                                p,
                                BrowserSearchEngine.values[i],
                              ),
                            ],
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: IosSpacing.s24),
                    // Quick access learning shortcuts
                    Padding(
                      padding: const EdgeInsets.only(left: 4, bottom: 10),
                      child: Text(
                        '快捷访问',
                        style: IosText.footnote(color: p.secondaryLabel)
                            .copyWith(fontWeight: FontWeight.w600),
                      ),
                    ),
                    if (isWide)
                      Row(
                        children: [
                          for (var i = 0; i < shortcuts.length; i++) ...[
                            Expanded(
                              child: _buildShortcutTile(
                                p,
                                title: shortcuts[i].title,
                                host: shortcuts[i].host,
                                url: shortcuts[i].url,
                                icon: shortcuts[i].icon,
                                color: shortcutColors[i],
                              ),
                            ),
                            if (i < shortcuts.length - 1)
                              const SizedBox(width: IosSpacing.s12),
                          ],
                        ],
                      )
                    else
                      Column(
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: _buildShortcutTile(
                                  p,
                                  title: shortcuts[0].title,
                                  host: shortcuts[0].host,
                                  url: shortcuts[0].url,
                                  icon: shortcuts[0].icon,
                                  color: shortcutColors[0],
                                ),
                              ),
                              const SizedBox(width: IosSpacing.s12),
                              Expanded(
                                child: _buildShortcutTile(
                                  p,
                                  title: shortcuts[1].title,
                                  host: shortcuts[1].host,
                                  url: shortcuts[1].url,
                                  icon: shortcuts[1].icon,
                                  color: shortcutColors[1],
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: IosSpacing.s12),
                          Row(
                            children: [
                              Expanded(
                                child: _buildShortcutTile(
                                  p,
                                  title: shortcuts[2].title,
                                  host: shortcuts[2].host,
                                  url: shortcuts[2].url,
                                  icon: shortcuts[2].icon,
                                  color: shortcutColors[2],
                                ),
                              ),
                              const SizedBox(width: IosSpacing.s12),
                              Expanded(
                                child: _buildShortcutTile(
                                  p,
                                  title: shortcuts[3].title,
                                  host: shortcuts[3].host,
                                  url: shortcuts[3].url,
                                  icon: shortcuts[3].icon,
                                  color: shortcutColors[3],
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    // Recent visits (hidden when empty)
                    AnimatedBuilder(
                      animation: InAppBrowserStore.instance,
                      builder: (ctx, _) {
                        final recent = InAppBrowserStore.instance.history
                            .where((h) => !isBingHomeUrl(h.url))
                            .take(4)
                            .toList();
                        if (recent.isEmpty) return const SizedBox.shrink();
                        return Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            const SizedBox(height: IosSpacing.s24),
                            Row(
                              children: [
                                Padding(
                                  padding: const EdgeInsets.only(left: 4),
                                  child: Text(
                                    '最近访问',
                                    style:
                                        IosText.footnote(color: p.secondaryLabel)
                                            .copyWith(
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                ),
                                const Spacer(),
                                TextButton(
                                  style: TextButton.styleFrom(
                                    minimumSize: const Size(44, 44),
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 8,
                                    ),
                                  ),
                                  onPressed: () => unawaited(
                                    InAppBrowserStore.instance
                                        .clearDataSince(null),
                                  ),
                                  child: Text(
                                    '清空',
                                    style: IosText.footnote(color: p.accent),
                                  ),
                                ),
                              ],
                            ),
                            CelstGroupedList(
                              dividerIndent: 54,
                              children: [
                                for (final item in recent)
                                  CelstGroupedRow(
                                    icon: Icons.history_rounded,
                                    iconBg: p.secondaryLabel,
                                    title: item.title.trim().isNotEmpty
                                        ? item.title.trim()
                                        : _displayUrl(item.url),
                                    subtitle: _displayUrl(item.url),
                                    showChevron: true,
                                    onTap: () =>
                                        unawaited(_navigateTo(item.url)),
                                  ),
                              ],
                            ),
                          ],
                        );
                      },
                    ),
                  ],
                ),
              ),
            ),
          );
        },
      );
  }

  Widget _buildSearchEngineChip(CelstPalette p, BrowserSearchEngine engine) {
    final selected = InAppBrowserStore.instance.searchEngine == engine;
    return PressableScale(
      child: GestureDetector(
        key: Key('browser-engine-chip-${engine.id}'),
        behavior: HitTestBehavior.opaque,
        onTap: () => unawaited(InAppBrowserStore.instance.setSearchEngine(engine)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Center(
            widthFactor: 1.0,
            child: AnimatedContainer(
              duration: const Duration(milliseconds: 140),
              padding: const EdgeInsets.symmetric(
                horizontal: IosSpacing.s12,
                vertical: IosSpacing.s8,
              ),
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(IosRadius.capsule),
                color: selected
                    ? p.accent.withValues(alpha: p.isDark ? 0.28 : 0.14)
                    : p.tertiaryFill,
                border: Border.all(
                  color: selected ? p.accent : p.borderSubtle,
                  width: selected ? 1.2 : 0.7,
                ),
              ),
              child: Text(
                engine.label,
                style: IosText.footnote(
                  color: selected ? p.accent : p.secondaryLabel,
                ).copyWith(
                  fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildShortcutTile(
    CelstPalette p, {
    required String title,
    required String host,
    required String url,
    required IconData icon,
    required Color color,
  }) {
    return PressableScale(
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => unawaited(_navigateTo(url)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 84),
          child: GlassSurface(
            backdrop: false,
            material: GlassMaterial.thin,
            shape: CelstShape.squircle(
              IosRadius.md,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            padding: const EdgeInsets.all(IosSpacing.s12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 36,
                  height: 36,
                  decoration: CelstShape.squircleDecoration(
                    radius: IosRadius.sm,
                    color: color.withValues(alpha: p.isDark ? 0.24 : 0.14),
                  ),
                  child: Icon(icon, size: 20, color: color),
                ),
                const SizedBox(height: IosSpacing.s8),
                Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: IosText.footnote(color: p.label).copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  host,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: IosText.caption2(color: p.secondaryLabel),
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
    final p = CelstColors.of(context);
    final browserBrightness = p.isDark ? Brightness.dark : Brightness.light;
    final isWide = MediaQuery.sizeOf(context).width >= 680;
    final bannerItem = _activeOrBannerDownload;

    final Widget mainContent;
    if (_returnedToApp || _isWeb || isOnlineAssessmentUrl(_currentUrl)) {
      mainContent = const Center(child: CircularProgressIndicator());
    } else if (_loadError) {
      mainContent = _buildErrorView(p);
    } else if (_useWebView) {
      mainContent = IndexedStack(
        index: _activeTabIndex.clamp(0, _tabs.isEmpty ? 0 : _tabs.length - 1),
        children: [
          for (final tab in _tabs)
            if (_isHomeUrl(tab.url))
              KeyedSubtree(
                key: ValueKey('browser-tab-${tab.id}-home'),
                child: _buildStartPage(p),
              )
            else
              KeyedSubtree(
                key: ValueKey('browser-tab-${tab.id}-web'),
                child: buildInAppWebView(
                  url: tab.url,
                  backgroundColor: p.secondaryGroupedBg,
                  brightness: browserBrightness,
                  onTitleChanged: (t) {
                    if (!mounted || t.isEmpty || _isHomeUrl(tab.url)) return;
                    tab.title = t;
                    InAppBrowserStore.instance.recordVisit(tab.url, t);
                    if (identical(tab, _activeTab)) {
                      setState(() => _title = t);
                    } else {
                      setState(() {});
                    }
                  },
                  onUrlChanged: (u) {
                    if (u.isEmpty) return;
                    if (isOnlineAssessmentUrl(u)) {
                      _handleOnlineAssessmentUrl(u);
                      return;
                    }
                    if (_isHomeUrl(u)) {
                      tab.url = u;
                      tab.title = '起始页';
                      tab.webCtrl = null;
                      tab.progress = 1.0;
                      tab.loadError = false;
                      tab.canGoBack = false;
                      tab.canGoForward = false;
                      if (mounted && identical(tab, _activeTab)) {
                        setState(() {
                          _currentUrl = u;
                          _title = '起始页';
                          _webCtrl = null;
                          _progress = 1.0;
                          _loadError = false;
                          _webCanGoBack = false;
                          _webCanGoForward = false;
                          _syncOmniboxText();
                        });
                      } else if (mounted) {
                        setState(() {});
                      }
                      return;
                    }
                    tab.url = u;
                    InAppBrowserStore.instance.recordVisit(u, tab.title);
                    if (mounted && identical(tab, _activeTab)) {
                      setState(() {
                        _currentUrl = u;
                        _syncOmniboxText();
                      });
                    }
                  },
                  onProgressChanged: (v) {
                    tab.progress = v;
                    if (mounted && identical(tab, _activeTab)) {
                      setState(() => _progress = v);
                    }
                  },
                  onHistoryChanged: (canBack, canFwd) {
                    tab.canGoBack = canBack;
                    tab.canGoForward = canFwd;
                    if (mounted && identical(tab, _activeTab)) {
                      setState(() {
                        _webCanGoBack = canBack;
                        _webCanGoForward = canFwd;
                      });
                    }
                  },
                  onOpenNewTab: (newUrl) {
                    if (mounted && newUrl.trim().isNotEmpty) {
                      _openNewTab(newUrl);
                    }
                  },
                  onControllerReady: (ctrl) {
                    tab.webCtrl = ctrl;
                    if (mounted && identical(tab, _activeTab)) {
                      setState(() => _webCtrl = ctrl);
                    }
                  },
                  onDownloadRequested: (req) {
                    if (mounted) {
                      unawaited(_startDownload(req));
                    }
                  },
                  onError: () {
                    tab.loadError = true;
                    tab.progress = 1.0;
                    if (mounted &&
                        !_returnedToApp &&
                        identical(tab, _activeTab)) {
                      setState(() {
                        _loadError = true;
                        _progress = 1.0;
                      });
                    }
                  },
                  onInterceptOnlineAssessment: _handleOnlineAssessmentUrl,
                ),
              ),
        ],
      );
    } else if (_isHomeUrl(_currentUrl)) {
      mainContent = _buildStartPage(p);
    } else {
      mainContent = _buildReaderBody(p);
    }

    return BackNavigationGuard(
      enableWebBeforeUnload: false,
      onBackRequested: () => unawaited(_goBack()),
      child: Scaffold(
        backgroundColor: _isHomeUrl(_currentUrl) ? Colors.transparent : p.canvasBg,
        body: Column(
          children: [
            if (isWide)
              SafeArea(bottom: false, child: _buildDesktopChromeHeader(p))
            else
              _buildMobileChromeHeader(p),
            Expanded(
              child: Stack(
                children: [
                  Positioned.fill(
                    child: MediaQuery.removePadding(
                      context: context,
                      removeTop: true,
                      removeBottom: !isWide,
                      child: mainContent,
                    ),
                  ),
                  if (bannerItem != null)
                    Positioned(
                      left: 0,
                      right: 0,
                      bottom: 0,
                      child: _buildDownloadBanner(p, bannerItem),
                    ),
                ],
              ),
            ),
            if (!isWide) _buildMobileChromeBottomBar(p),
          ],
        ),
      ),
    );
  }

  Widget _buildReaderBody(CelstPalette p) {
    if (_readerLoading) {
      return const Center(child: CircularProgressIndicator());
    }
    return ListView.separated(
      padding: EdgeInsets.fromLTRB(
        IosSpacing.s16,
        IosSpacing.s16,
        IosSpacing.s16,
        _activeOrBannerDownload != null ? 96 : IosSpacing.s32,
      ),
      itemCount: _readerBlocks.length,
      separatorBuilder: (_, __) => const SizedBox(height: 10),
      itemBuilder: (context, idx) {
        final b = _readerBlocks[idx];
        if (b.href != null && b.href!.isNotEmpty) {
          final isDl = b.isDownload || isLikelyDownloadUrl(b.href!);
          return Material(
            color: p.secondaryGroupedBg,
            shape: CelstShape.squircle(
              IosRadius.sm,
              side: BorderSide(color: p.borderSubtle, width: 0.6),
            ),
            child: InkWell(
              customBorder: CelstShape.squircle(IosRadius.sm),
              onTap: () {
                if (isDl && !isOnlineAssessmentUrl(b.href!)) {
                  unawaited(
                    _startDownload(
                      BrowserDownloadRequest(
                        url: b.href!,
                        suggestedFilename: b.suggestedFilename,
                        referer: _currentUrl,
                      ),
                    ),
                  );
                } else {
                  unawaited(_loadReaderUrl(b.href!, pushHistory: true));
                }
              },
              child: Padding(
                padding:
                    const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                child: Row(
                  children: [
                    Icon(
                      isDl ? Icons.download_rounded : Icons.link_rounded,
                      size: 16,
                      color: p.accent,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        b.text,
                        style: IosText.subheadline(color: p.accent)
                            .copyWith(fontWeight: FontWeight.w500),
                      ),
                    ),
                    Icon(
                      Icons.chevron_right_rounded,
                      size: 18,
                      color: p.tertiaryLabel,
                    ),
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

String? _lookupHeaderCaseInsensitive(Map<String, String> headers, String key) {
  final lower = key.toLowerCase();
  for (final entry in headers.entries) {
    if (entry.key.toLowerCase() == lower) {
      return entry.value;
    }
  }
  return null;
}

class _ReaderBlock {
  final String text;
  final bool isHeading;
  final String? href;
  final bool isDownload;
  final String? suggestedFilename;

  const _ReaderBlock({
    required this.text,
    this.isHeading = false,
    this.href,
    this.isDownload = false,
    this.suggestedFilename,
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
      ? decodeEntities(titleMatch.group(1)!.replaceAll(RegExp(r'<[^>]+>'), ''))
          .trim()
      : '';

  final cleaned = rawHtml
      .replaceAll(RegExp(r'<script[\s\S]*?</script>', caseSensitive: false), ' ')
      .replaceAll(RegExp(r'<style[\s\S]*?</style>', caseSensitive: false), ' ')
      .replaceAll(
        RegExp(r'<noscript[\s\S]*?</noscript>', caseSensitive: false),
        ' ',
      )
      .replaceAll(RegExp(r'<!--[\s\S]*?-->'), ' ');

  final blocks = <_ReaderBlock>[];
  final tokenRe = RegExp(
    r'<(h[1-3]|p|li|a)([^>]*)>([\s\S]*?)</\1>',
    caseSensitive: false,
  );
  final hrefRe = RegExp(r'''href\s*=\s*["']([^"']+)["']''', caseSensitive: false);
  final dlAttrRe = RegExp(
    r'''(?:^|\s)download(?:\s*=\s*["']([^"']*)["'])?(?=\s|$)''',
    caseSensitive: false,
  );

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
        final rawHref = hm.group(1)!.trim();
        final resolved = baseUri.resolve(rawHref).toString();
        if (resolved.startsWith('http://') ||
            resolved.startsWith('https://') ||
            resolved.startsWith('data:')) {
          final dlMatch = dlAttrRe.firstMatch(attrs);
          final isDl = dlMatch != null || isLikelyDownloadUrl(resolved);
          final suggested = dlMatch?.group(1)?.trim();
          blocks.add(
            _ReaderBlock(
              text: inner,
              href: resolved,
              isDownload: isDl,
              suggestedFilename:
                  (suggested != null && suggested.isNotEmpty) ? suggested : null,
            ),
          );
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
      blocks.add(
        _ReaderBlock(text: plain.substring(0, plain.length.clamp(0, 6000))),
      );
    }
  }
  return _ParsedHtml(title, blocks);
}
