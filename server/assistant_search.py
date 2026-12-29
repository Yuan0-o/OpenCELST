#!/usr/bin/env python3
"""Silent Bing-first web search and SSRF-safe public page snippet fetcher.

Pure Python stdlib (+ optional httpx) so unit tests run in minimal CI environments
without FastAPI installed. Used by ``server/assistant.py`` to silently invoke the
built-in Bing search engine when Aure needs external or real-time information.
"""
from __future__ import annotations

import asyncio
import base64
import html as _html
import ipaddress
import re
import socket
import urllib.request
import xml.etree.ElementTree as ET
from typing import Optional, Sequence
from urllib.parse import parse_qs, quote_plus, urlparse

PLACEHOLDER_HOSTS = frozenset({
    "example.com",
    "www.example.com",
    "example.org",
    "example.net",
})

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

_SEARCH_TRIGGER_RE = re.compile(
    r"("
    r"搜一下|搜一搜|搜下|帮我搜|给我搜|去搜|搜索|搜查|搜|"
    r"查一下|查一查|查下|帮我查|给我查|查找|查询|检索|"
    r"浏览器|网页|联网|上网|网上查|网上搜|在线查|必应|百度|谷歌|维基|"
    r"最新|新闻|今天(?:的)?(?:天气|新闻|热点|日期|星期|汇率|比赛|发生)|"
    r"昨天|明天|近期|目前|现在|天气|官网|什么时候|报名时间|考试时间|分数线|"
    r"政策|公告|价格|发布|版本|2026|2027|https?://|"
    r"什么是|是谁|哪里可以|介绍一下|科普|"
    r"\b(?:bing|google|wiki|search|look\s*up|browse|latest|news|weather)\b"
    r")",
    re.IGNORECASE,
)

# Careful: standalone "搜" should not match unrelated words like "搜集" is fine to search,
# while pure study prompts must stay fast without network calls.
_STUDY_NO_SEARCH_RE = re.compile(
    r"^(?:帮我分析最近的成绩|给我制定今天的练习计划|part\s*[abc]\s*怎么.*|你好[呀啊吗~！!]*)$",
    re.IGNORECASE,
)

_EXPLICIT_URL_RE = re.compile(r"https://[^\s\]\)<>\"']+", re.IGNORECASE)

_FILLER_PREFIX_RE = re.compile(
    r"^(?:请(?:你)?|麻烦(?:你)?|能(?:不能)?|可以|帮我|给我|你|去|再|先|"
    r"用|通过|打开|调用|使用|内置的?|必应|bing|谷歌|google|百度|"
    r"浏览器|网络|联网|网页|上网|静默|搜索|搜一下|搜一搜|搜下|搜|"
    r"查一下|查一查|查下|查找|查询|检索|看一下|看看|了解下|了解一下|"
    r"关于|一下|下|[,，。.:：;；!！?？\s])+",
    re.IGNORECASE,
)

_FILLER_SUFFIX_RE = re.compile(
    r"(?:一下|一搜|一查|搜索|搜下|查下|吧|呢|吗|呀|哦|啊|"
    r"是什么|是谁|怎么样|的信息|的资料|相关内容|最新消息|"
    r"[,，。.:：;；!！?？\s])+$",
    re.IGNORECASE,
)


def is_placeholder_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
        return not host or host in PLACEHOLDER_HOSTS or host.endswith(".example.com")
    except Exception:
        return True


def strip_html_tags(raw: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", raw or "", flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<noscript[\s\S]*?</noscript>", " ", text, flags=re.I)
    text = re.sub(r"<!--[\s\S]*?-->", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def should_silent_search(query: str) -> bool:
    q = (query or "").strip()
    if len(q) < 2:
        return False
    if _STUDY_NO_SEARCH_RE.match(q):
        return False
    return bool(_SEARCH_TRIGGER_RE.search(q))


def extract_explicit_urls(raw_text: str, *, limit: int = 1) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for match in _EXPLICIT_URL_RE.findall(raw_text or ""):
        clean = match.rstrip(".,;:!?。，；：！？")
        if not clean or clean in seen or is_placeholder_url(clean):
            continue
        seen.add(clean)
        urls.append(clean)
        if len(urls) >= limit:
            break
    return urls


def extract_search_query(raw_text: str) -> str:
    """Strip conversational browser-invocation phrasing to obtain a clean search query."""
    cleaned = re.sub(r"https?://\S+", " ", raw_text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        urls = extract_explicit_urls(raw_text, limit=1)
        if urls:
            return urlparse(urls[0]).netloc
        return ""

    candidate = cleaned
    for _ in range(4):
        next_c = _FILLER_PREFIX_RE.sub("", candidate).strip()
        next_c = _FILLER_SUFFIX_RE.sub("", next_c).strip()
        if next_c == candidate:
            break
        candidate = next_c

    candidate = re.sub(r"\s+", " ", candidate).strip(" \"'“”‘’「」『』()（）")
    if len(candidate) >= 2:
        return candidate[:120]
    if candidate and re.match(r"^[A-Za-z0-9]$", candidate):
        return candidate
    return cleaned[:120]


def _decode_bing_redirect_url(raw_url: str) -> str:
    """Decode Bing ``/ck/a?...&u=a1<base64url>`` click-tracking URLs to the real target."""
    url = _html.unescape((raw_url or "").strip())
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host.endswith("bing.com") and parsed.path.startswith("/ck/a"):
            qs = parse_qs(parsed.query)
            u_vals = qs.get("u") or []
            if u_vals:
                token = u_vals[0]
                if token.startswith("a1"):
                    b64 = token[2:]
                    pad = "=" * ((4 - len(b64) % 4) % 4)
                    decoded = base64.urlsafe_b64decode(b64 + pad).decode("utf-8", errors="ignore").strip()
                    if decoded.startswith(("http://", "https://")):
                        return decoded
    except Exception:
        pass
    return url


def parse_bing_rss(xml_text: str, *, max_results: int = 5) -> list[dict[str, str]]:
    if not xml_text or "<item>" not in xml_text:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    for item in root.findall(".//item"):
        title = strip_html_tags(item.findtext("title") or "")
        link = _decode_bing_redirect_url(item.findtext("link") or "")
        desc = strip_html_tags(item.findtext("description") or "")
        if not link.startswith(("http://", "https://")) or is_placeholder_url(link):
            continue
        if link in seen:
            continue
        seen.add(link)
        out.append({"title": title[:120], "url": link, "snippet": desc[:320]})
        if len(out) >= max_results:
            break
    return out


def parse_bing_html(html_text: str, *, max_results: int = 5) -> list[dict[str, str]]:
    if not html_text:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    blocks = re.findall(r'<li[^>]*class="[^"]*\bb_algo\b[^"]*"[^>]*>([\s\S]*?)</li>', html_text, re.I)
    for block in blocks:
        hm = re.search(r'<h2[^>]*>[\s\S]*?<a[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>', block, re.I)
        if not hm:
            continue
        link = _decode_bing_redirect_url(hm.group(1))
        if not link.startswith(("http://", "https://")) or is_placeholder_url(link):
            continue
        if link in seen:
            continue
        title = strip_html_tags(hm.group(2))
        sm = re.search(
            r'<div[^>]*class="[^"]*\bb_caption\b[^"]*"[^>]*>([\s\S]*?)</div>|<p[^>]*>([\s\S]*?)</p>',
            block,
            re.I,
        )
        snip = strip_html_tags((sm.group(1) or sm.group(2) or "") if sm else "")
        seen.add(link)
        out.append({"title": title[:120], "url": link, "snippet": snip[:320]})
        if len(out) >= max_results:
            break
    return out


def parse_ddg_html(html_text: str, *, max_results: int = 5) -> list[dict[str, str]]:
    if not html_text:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    blocks = re.findall(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>'
        r'(?:[\s\S]*?<a[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>)?',
        html_text,
        re.S | re.I,
    )
    for raw_href, raw_title, raw_snip in blocks:
        link = _html.unescape(raw_href)
        if "uddg=" in link:
            qs = parse_qs(urlparse(link).query)
            if qs.get("uddg"):
                link = qs["uddg"][0]
        if not link.startswith(("http://", "https://")) or is_placeholder_url(link):
            continue
        if link in seen:
            continue
        seen.add(link)
        out.append({
            "title": strip_html_tags(raw_title)[:120],
            "url": link,
            "snippet": strip_html_tags(raw_snip)[:320],
        })
        if len(out) >= max_results:
            break
    return out


def _is_public_ip_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False
    return bool(infos)


def _validate_public_https_url_sync(url: str) -> Optional[str]:
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    if is_placeholder_url(raw):
        return None
    if not _is_public_ip_host(parsed.hostname):
        return None
    return raw


def _http_get_text_urllib(url: str, *, timeout: float = 5.5, max_bytes: int = 512_000) -> tuple[int, str, str]:
    req = urllib.request.Request(url, headers=_DEFAULT_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200) or 200
        ctype = (resp.headers.get("Content-Type") or "").lower()
        data = resp.read(max_bytes)
        return int(status), ctype, data.decode("utf-8", errors="replace")


async def _http_get_text(url: str, *, timeout: float = 5.5, max_bytes: int = 512_000) -> tuple[int, str, str]:
    try:
        import httpx  # type: ignore
    except ImportError:
        return await asyncio.to_thread(_http_get_text_urllib, url, timeout=timeout, max_bytes=max_bytes)

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers=_DEFAULT_HEADERS) as client:
        async with client.stream("GET", url) as resp:
            ctype = (resp.headers.get("content-type") or "").lower()
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                total += len(chunk)
                if total >= max_bytes:
                    break
            raw = b"".join(chunks)[:max_bytes]
            return int(resp.status_code), ctype, raw.decode("utf-8", errors="replace")


async def silent_web_search(query: str, *, max_results: int = 5) -> list[dict[str, str]]:
    """Silent Bing-first web search with RSS, HTML, and DuckDuckGo fallbacks."""
    q = (query or "").strip()[:180]
    if not q:
        return []
    limit = max(1, min(8, int(max_results)))
    encoded = quote_plus(q)
    strategies = (
        (f"https://www.bing.com/search?q={encoded}&format=rss&mkt=zh-CN", parse_bing_rss, 5.0),
        (f"https://cn.bing.com/search?q={encoded}&format=rss", parse_bing_rss, 5.0),
        (f"https://www.bing.com/search?q={encoded}&mkt=zh-CN", parse_bing_html, 5.5),
        (f"https://html.duckduckgo.com/html/?q={encoded}", parse_ddg_html, 6.0),
    )
    for url, parser, timeout in strategies:
        try:
            status, _ctype, body = await _http_get_text(url, timeout=timeout)
            if status != 200 or not body:
                continue
            parsed = parser(body, max_results=limit)
            if parsed:
                return parsed
        except Exception:
            continue
    return []


async def fetch_public_url_snippet(url: str, *, timeout: float = 5.0) -> Optional[dict[str, str]]:
    """SSRF-safe fetch returning a short readable excerpt of a public https:// page."""
    safe_url = await asyncio.to_thread(_validate_public_https_url_sync, url)
    if not safe_url:
        return None
    try:
        status, ctype, body = await _http_get_text(safe_url, timeout=timeout, max_bytes=262_144)
    except Exception:
        return None
    if status != 200 or not body:
        return None
    if ctype and not ("text/html" in ctype or "text/plain" in ctype or "application/xhtml+xml" in ctype):
        return None
    title_match = re.search(r"<title[^>]*>([\s\S]*?)</title>", body, re.I)
    title = strip_html_tags(title_match.group(1)) if title_match else urlparse(safe_url).netloc
    snippet = strip_html_tags(body)[:1200]
    if not snippet:
        return None
    return {"title": title[:120], "url": safe_url, "snippet": snippet}


def format_search_context(
    query: str,
    results: Sequence[dict[str, str]],
    *,
    fetched_pages: Sequence[dict[str, str]] = (),
) -> str:
    if not results and not fetched_pages:
        return ""
    lines = [
        "【联网检索资料（系统已在后台通过内置必应引擎静默完成检索，请直接基于以下真实资料回答用户，"
        "严禁声称自己没有浏览器或无法联网）】"
    ]
    if query:
        lines.append(f"检索关键词：{query}")
    for idx, r in enumerate(results, 1):
        lines.append(f"{idx}. {r.get('title', '')} — {r.get('url', '')}\n   {r.get('snippet', '')}")
    for page in fetched_pages:
        lines.append(
            f"网页正文摘要：{page.get('title', '')} — {page.get('url', '')}\n   {page.get('snippet', '')}"
        )
    return "\n".join(lines)
