import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

const Set<String> _kPlaceholderHosts = {
  'example.com',
  'www.example.com',
  'example.org',
  'example.net',
};

final RegExp _kSearchTriggerRe = RegExp(
  r'('
  r'搜一下|搜一搜|搜下|帮我搜|给我搜|去搜|搜索|搜查|搜|'
  r'查一下|查一查|查下|帮我查|给我查|查找|查询|检索|'
  r'浏览器|网页|联网|上网|网上查|网上搜|在线查|必应|百度|谷歌|维基|'
  r'最新|新闻|今天(?:的)?(?:天气|新闻|热点|日期|星期|汇率|比赛|发生)|'
  r'昨天|明天|近期|目前|现在|天气|官网|什么时候|报名时间|考试时间|分数线|'
  r'政策|公告|价格|发布|版本|2026|2027|https?://|'
  r'什么是|是谁|哪里可以|介绍一下|科普|'
  r'\b(?:bing|google|wiki|search|look\s*up|browse|latest|news|weather)\b'
  r')',
  caseSensitive: false,
);

final RegExp _kStudyNoSearchRe = RegExp(
  r'^(?:帮我分析最近的成绩|给我制定今天的练习计划|part\s*[abc]\s*怎么.*|你好[呀啊吗~！!]*)$',
  caseSensitive: false,
);

final RegExp _kFillerPrefixRe = RegExp(
  r'^(?:请(?:你)?|麻烦(?:你)?|能(?:不能)?|可以|帮我|给我|你|去|再|先|'
  r'用|通过|打开|调用|使用|内置的?|必应|bing|谷歌|google|百度|'
  r'浏览器|网络|联网|网页|上网|静默|搜索|搜一下|搜一搜|搜下|搜|'
  r'查一下|查一查|查下|查找|查询|检索|看一下|看看|了解下|了解一下|'
  r'关于|一下|下|[,，。.:：;；!！?？\s])+',
  caseSensitive: false,
);

final RegExp _kFillerSuffixRe = RegExp(
  r'(?:一下|一搜|一查|搜索|搜下|查下|吧|呢|吗|呀|哦|啊|'
  r'是什么|是谁|怎么样|的信息|的资料|相关内容|最新消息|'
  r'[,，。.:：;；!！?？\s])+$',
  caseSensitive: false,
);

bool _isPlaceholderUrl(String url) {
  final uri = Uri.tryParse(url);
  final host = (uri?.host ?? '').toLowerCase().replaceAll(RegExp(r'\.+$'), '');
  return host.isEmpty ||
      _kPlaceholderHosts.contains(host) ||
      host.endsWith('.example.com');
}

String _unescapeHtmlEntities(String input) {
  var out = input
      .replaceAll('&amp;', '&')
      .replaceAll('&lt;', '<')
      .replaceAll('&gt;', '>')
      .replaceAll('&quot;', '"')
      .replaceAll('&#39;', "'")
      .replaceAll('&apos;', "'")
      .replaceAll('&nbsp;', ' ');
  out = out.replaceAllMapped(RegExp(r'&#x([0-9a-fA-F]+);'), (m) {
    final code = int.tryParse(m.group(1) ?? '', radix: 16);
    return code != null ? String.fromCharCode(code) : m.group(0)!;
  });
  out = out.replaceAllMapped(RegExp(r'&#(\d+);'), (m) {
    final code = int.tryParse(m.group(1) ?? '');
    return code != null ? String.fromCharCode(code) : m.group(0)!;
  });
  return out;
}

String _stripHtmlTags(String raw) {
  var text = raw.replaceAll(
    RegExp(r'<script[\s\S]*?</script>', caseSensitive: false),
    ' ',
  );
  text = text.replaceAll(
    RegExp(r'<style[\s\S]*?</style>', caseSensitive: false),
    ' ',
  );
  text = text.replaceAll(
    RegExp(r'<!--[\s\S]*?-->', caseSensitive: false),
    ' ',
  );
  text = text.replaceAll(RegExp(r'<[^>]+>'), ' ');
  text = _unescapeHtmlEntities(text);
  return text.replaceAll(RegExp(r'\s+'), ' ').trim();
}

String _stripCdata(String raw) {
  var s = raw.trim();
  if (s.startsWith('<![CDATA[') && s.endsWith(']]>')) {
    s = s.substring(9, s.length - 3);
  }
  return s;
}

String _decodeBingRedirectUrl(String rawUrl) {
  final url = _unescapeHtmlEntities(rawUrl.trim());
  if (url.isEmpty) return '';
  final uri = Uri.tryParse(url);
  if (uri == null) return url;
  if (uri.host.toLowerCase().endsWith('bing.com') &&
      uri.path.startsWith('/ck/a')) {
    final token = uri.queryParameters['u'] ?? '';
    if (token.startsWith('a1') && token.length > 2) {
      try {
        var b64 = token.substring(2);
        final mod = b64.length % 4;
        if (mod != 0) b64 = b64.padRight(b64.length + (4 - mod), '=');
        final decoded = utf8.decode(base64Url.decode(b64), allowMalformed: true).trim();
        if (decoded.startsWith('http://') || decoded.startsWith('https://')) {
          return decoded;
        }
      } catch (_) {}
    }
  }
  return url;
}

/// Returns true when the user prompt likely benefits from silent real-time search.
bool shouldSilentSearch(String query) {
  final q = query.trim();
  if (q.length < 2) return false;
  if (_kStudyNoSearchRe.hasMatch(q)) return false;
  return _kSearchTriggerRe.hasMatch(q);
}

/// Extracts a concise Bing search query from natural Chinese/English phrasing.
String extractSearchQuery(String rawText) {
  final cleaned = rawText
      .replaceAll(RegExp(r'https?://\S+'), ' ')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();
  if (cleaned.isEmpty) {
    final m = RegExp(r'https://[^\s\]\)<>"' "'" r']+', caseSensitive: false)
        .firstMatch(rawText);
    if (m != null) {
      final host = Uri.tryParse(m.group(0)!)?.host ?? '';
      return host;
    }
    return '';
  }
  var candidate = cleaned;
  for (var i = 0; i < 4; i++) {
    final next = candidate
        .replaceFirst(_kFillerPrefixRe, '')
        .trim()
        .replaceFirst(_kFillerSuffixRe, '')
        .trim();
    if (next == candidate) break;
    candidate = next;
  }
  candidate = candidate
      .replaceAll(RegExp(r'\s+'), ' ')
      .replaceAll(RegExp(r'''^[\s"'“”‘’「」『』()（）]+|[\s"'“”‘’「」『』()（）]+$'''), '');
  if (candidate.length >= 2) {
    return candidate.length > 120 ? candidate.substring(0, 120) : candidate;
  }
  if (candidate.length == 1 && RegExp(r'^[A-Za-z0-9]$').hasMatch(candidate)) {
    return candidate;
  }
  return cleaned.length > 120 ? cleaned.substring(0, 120) : cleaned;
}

/// Parses Bing RSS XML into compact `{title, url, snippet}` records.
List<Map<String, String>> parseBingRss(
  String xmlText, {
  int maxResults = 5,
}) {
  if (xmlText.isEmpty || !xmlText.contains('<item>')) return const [];
  final itemRe = RegExp(r'<item>([\s\S]*?)</item>', caseSensitive: false);
  final out = <Map<String, String>>[];
  final seen = <String>{};

  String tagText(String block, String tag) {
    final m = RegExp('<$tag[^>]*>([\\s\\S]*?)</$tag>', caseSensitive: false)
        .firstMatch(block);
    if (m == null) return '';
    return _stripHtmlTags(_stripCdata(m.group(1) ?? ''));
  }

  for (final match in itemRe.allMatches(xmlText)) {
    final block = match.group(1) ?? '';
    final title = tagText(block, 'title');
    final link = _decodeBingRedirectUrl(tagText(block, 'link'));
    final snippet = tagText(block, 'description');
    if (!(link.startsWith('http://') || link.startsWith('https://')) ||
        _isPlaceholderUrl(link)) {
      continue;
    }
    if (!seen.add(link)) continue;
    out.add({
      'title': title.length > 120 ? title.substring(0, 120) : title,
      'url': link,
      'snippet': snippet.length > 320 ? snippet.substring(0, 320) : snippet,
    });
    if (out.length >= maxResults) break;
  }
  return out;
}

/// Queries Bing RSS directly from a native device (zero API key, zero VPS scraping)
/// and returns a compact formatted context block capped at 3000 chars.
/// Always returns `null` on Web (browser CORS) or on any error/timeout.
Future<String?> buildLocalSearchContext(
  String userMessage, {
  http.Client? client,
  Duration timeout = const Duration(seconds: 4),
  int maxResults = 5,
  int maxChars = 3000,
}) async {
  if (kIsWeb) return null;
  if (!shouldSilentSearch(userMessage)) return null;
  final query = extractSearchQuery(userMessage);
  if (query.isEmpty) return null;

  final encoded = Uri.encodeQueryComponent(query);
  final endpoints = <String>[
    'https://cn.bing.com/search?q=$encoded&format=rss',
    'https://www.bing.com/search?q=$encoded&format=rss&mkt=zh-CN',
  ];
  final owned = client == null;
  final httpClient = client ?? http.Client();
  try {
    List<Map<String, String>> results = const [];
    for (final url in endpoints) {
      try {
        final resp = await httpClient
            .get(
              Uri.parse(url),
              headers: const {
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'User-Agent':
                    'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
              },
            )
            .timeout(timeout);
        if (resp.statusCode != 200) continue;
        final body = utf8.decode(resp.bodyBytes, allowMalformed: true);
        final parsed = parseBingRss(body, maxResults: maxResults);
        if (parsed.isNotEmpty) {
          results = parsed;
          break;
        }
      } catch (_) {
        continue;
      }
    }
    if (results.isEmpty) return null;
    final sb = StringBuffer('[网页实时检索结果（关键词：$query）]\n');
    for (var i = 0; i < results.length; i++) {
      final item = results[i];
      final title = item['title'] ?? '';
      final url = item['url'] ?? '';
      final snippet = item['snippet'] ?? '';
      sb.writeln('${i + 1}. $title');
      if (snippet.isNotEmpty) sb.writeln('   摘要：$snippet');
      if (url.isNotEmpty) sb.writeln('   来源：$url');
    }
    final formatted = sb.toString().trim();
    if (formatted.length > maxChars) {
      return '${formatted.substring(0, maxChars - 1)}…';
    }
    return formatted;
  } finally {
    if (owned) {
      httpClient.close();
    }
  }
}
