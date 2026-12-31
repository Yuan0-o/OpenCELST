#!/usr/bin/env python3
"""生成 issue / changelog / license / login / signup 五个单文件静态页。

共享部分（favicon / logo 的 base64、防闪烁主题脚本、主题 token、顶栏、页脚、主题切换与返回官网逻辑）
全部**从 download.html 原样抽取**，保证与下载页像素级一致、不手打 base64。

用法：python3 landing/tools/build_community_pages.py
产物：landing/issue/index.html、landing/changelog/index.html、landing/license/index.html、
      landing/login/index.html、landing/signup/index.html
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

LANDING = Path(__file__).resolve().parent.parent
SRC = LANDING / "download.html"
LICENSE_FILE = LANDING.parent / "LICENSE"


def between(s: str, start: str, end: str, *, include_end: bool = True) -> str:
    i = s.index(start)
    j = s.index(end, i)
    return s[i : j + (len(end) if include_end else 0)]


def extract(src: str) -> dict:
    favicon = re.search(r'<link rel="icon"[^>]*>', src).group(0)
    head_script = re.search(r'<script id="oc-theme-boot">.*?</script>', src, re.S).group(0)
    css_base = between(src, "html[data-theme=dark]{", "/* hero */", include_end=False)
    css_foot = between(src, "footer{border-top", ".foot-bottom{border-top:1px solid var(--line);padding-top:20px;text-align:center;color:var(--dim);line-height:1.7}")
    css_toast = between(src, "/* toast */", ".toast span.fn{word-break:break-all}")
    header = between(src, '<header class="nav" id="nav">', "</header>")
    js_common = between(src, "function esc(s){", "onScroll(); addEventListener('scroll', onScroll, {passive:true});")
    for name, val in list(locals().items()):
        if isinstance(val, str) and not val:
            raise SystemExit(f"extract failed: {name}")
    return {
        "favicon": favicon,
        "head_script": head_script,
        "css_base": css_base,
        "css_foot": css_foot,
        "css_toast": css_toast,
        "header": header,
        "js_common": js_common,
    }


CSS_SHARED_TAIL = r"""
main{flex:1;padding-bottom:56px}
.hero{padding:56px 0 24px;text-align:center}
.eyebrow{font:600 12px var(--mono);letter-spacing:.14em;color:var(--cyan);text-transform:uppercase}
h1{font-size:clamp(30px,5vw,50px);line-height:1.15;font-weight:700;letter-spacing:-.02em;margin-top:12px}
.grad{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.lead{max-width:620px;margin:14px auto 0;color:var(--muted);font-size:clamp(15px,1.8vw,17px)}
.narrow{max-width:760px;margin:0 auto}
.card{border:1px solid var(--line);border-radius:var(--radius);background:var(--panel);padding:24px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:2px 10px;border-radius:99px;border:1px solid var(--line2);font:500 12px var(--mono);color:var(--muted);white-space:nowrap}
.pill i{width:7px;height:7px;border-radius:50%;background:var(--dim)}
.pill.ok i{background:var(--g)}.pill.wait i{background:var(--y)}.pill.info i{background:var(--cyan)}.pill.mute i{background:var(--dim)}
.notice{margin:0 auto 16px;padding:10px 14px;border-radius:12px;border:1px solid var(--warn-line);background:var(--warn-bg);font-size:13px;max-width:760px}
.notice[hidden]{display:none}
.skel{display:block;height:14px;border-radius:6px;margin:10px 0;background:linear-gradient(90deg,var(--surface-2),var(--line2),var(--surface-2));background-size:200% 100%;animation:sk 1.2s infinite linear}
@keyframes sk{to{background-position:-200% 0}}
.empty{text-align:center;color:var(--muted);padding:40px 0}
.btn-sm{height:36px;padding:0 14px;font-size:13.5px;border-radius:10px}
.mail-link{color:var(--cyan);text-decoration:underline;text-underline-offset:2px}
footer a.cur{color:var(--text)}
@media (hover:hover) and (pointer:fine){
  .btn-primary:hover{transform:translateY(-1px);box-shadow:0 10px 30px -8px var(--pri-shadow)}
  .btn-ghost:hover:not([disabled]){border-color:var(--btn-hover-line);background:var(--surface-2)}
  .back:hover,.icon-btn:hover{background:var(--surface-2);color:var(--text)}
  footer a:hover{color:var(--text)}
}
@media (max-width:720px){
  :root{--nav-h:56px}
  .wrap{padding:0 16px}
  .nav{padding-top:env(safe-area-inset-top);background:var(--nav-bg);backdrop-filter:saturate(160%) blur(16px);-webkit-backdrop-filter:saturate(160%) blur(16px);border-color:var(--line)}
  .brand{font-size:16px}.brand .logo{width:26px;height:26px}
  .back{width:44px;height:44px;padding:0;justify-content:center}.back span{display:none}
  .icon-btn{width:44px;height:44px}
  .hero{padding:32px 0 12px}
  .card{padding:18px}
  .toast{right:16px;left:16px;bottom:calc(16px + env(safe-area-inset-bottom));max-width:none;justify-content:center;text-align:center}
  .foot-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:18px 24px}
  .foot-col a{min-height:44px;font-size:14.5px}
}
@media (prefers-reduced-motion:reduce){.skel{animation:none}#themeBtn svg{transition:none}.toast{transition:opacity .2s;transform:none}}
html[data-oc-in-app-browser="1"] .nav{padding-top:0 !important}
html[data-oc-in-app-browser="1"] .menu{top:calc(var(--nav-h) + 8px) !important;max-height:calc(100dvh - var(--nav-h) - 20px) !important}
::view-transition-old(root),::view-transition-new(root){animation:none;mix-blend-mode:normal}
"""

JS_SHARED_HEAD = r"""var reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
var $ = function(id){ return document.getElementById(id); };
var API = 'https://api.opencelst.cv';
(function(){ try { var q = new URLSearchParams(location.search).get('api');
  if (q && /^(localhost|127\.0\.0\.1)$/.test(location.hostname) && /^http:\/\/(localhost|127\.0\.0\.1):\d+$/.test(q)) API = q; } catch (e) {} })();
var toastTimer = 0;
function toast(html){ var t = $('toast'); t.innerHTML = html; t.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(function(){ t.classList.remove('show'); }, 3200); }
function copyText(s){
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(s);
  return new Promise(function(res, rej){ try { var ta = document.createElement('textarea'); ta.value = s; ta.style.position = 'fixed'; ta.style.opacity = '0'; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); res(); } catch (e) { rej(e); } });
}
function fmtDate(iso){ try { var d = new Date(iso); if (isNaN(d)) return ''; return d.toLocaleString('zh-CN', { timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false }); } catch (e) { return ''; } }
async function api(path, opts){
  opts = opts || {};
  var ctl = new AbortController(), tm = setTimeout(function(){ ctl.abort(); }, opts.timeout || 15000);
  try {
    var r = await fetch(API + path, { method: opts.method || 'GET', headers: opts.headers || {}, body: opts.body, signal: ctl.signal, credentials: opts.credentials || 'omit', cache: opts.cache || 'default' });
    var j = null; try { j = await r.json(); } catch (e) {}
    if (!r.ok || !j || j.ok === false) {
      var serverMsg = j && (j.error || j.detail);
      var fallbackMsg;
      if (r.status === 409) fallbackMsg = '用户名或邮箱已被占用，请更换后重试';
      else if (r.status === 429) fallbackMsg = '操作过于频繁，请稍后再试';
      else if (r.status === 502 || r.status === 503 || r.status === 504) fallbackMsg = '服务响应异常，请稍后重试';
      else fallbackMsg = '请求失败，请稍后重试（' + r.status + '）';
      var err = new Error(serverMsg || fallbackMsg);
      err.status = r.status; err.data = j;
      if (j && typeof j.retry_after === 'number') err.retryAfter = j.retry_after;
      throw err;
    }
    return j;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('网络超时，请稍后再试');
    if (e instanceof TypeError) throw new Error('网络连接失败，请检查网络后重试');
    throw e;
  } finally { clearTimeout(tm); }
}
"""


def footer(current: str) -> str:
    product_links = [
        ("https://app.opencelst.cv", "在线测评", ''),
        ("https://opencelst.cv/download", "下载", ""),
        ("https://opencelst.cv/changelog", "更新日志", ""),
    ]
    resource_links = [
        ("https://exercise.opencelst.cv", "试题资源", ""),
        ("https://opencelst.cv/license", "许可证", ""),
        ("https://github.com/Yuan0-o/OpenCELST", "GitHub", ' target="_blank" rel="noopener"'),
    ]

    def _render(items: list[tuple[str, str, str]]) -> str:
        lines = []
        for href, label, extra in items:
            cur_attr = ' class="cur" aria-current="page"' if label == current else ""
            lines.append(f'        <a href="{href}"{extra}{cur_attr}>{label}</a>')
        return "\n".join(lines)

    return (
        "<footer>\n"
        '  <div class="wrap foot-wrap">\n'
        '    <div class="foot-top">\n'
        '      <a class="foot-brand" href="https://opencelst.cv" data-home-nav aria-label="OpenCELST 官网">\n'
        '        <span class="logo" role="img" aria-label="OpenCELST"></span>\n'
        "        <span>OpenCELST</span>\n"
        "      </a>\n"
        "    </div>\n"
        '    <nav class="foot-grid" aria-label="页脚导航">\n'
        '      <div class="foot-col">\n'
        "        <h4>产品</h4>\n"
        + _render(product_links)
        + "\n      </div>\n"
        '      <div class="foot-col">\n'
        "        <h4>资源</h4>\n"
        + _render(resource_links)
        + "\n      </div>\n"
        "    </nav>\n"
        '    <div class="foot-bottom">© <span id="yr">2027</span> OpenCELST · MIT License</div>\n'
        "  </div>\n"
        "</footer>"
    )


def page(
    parts: dict,
    *,
    title: str,
    desc: str,
    url: str,
    pg: str,
    csp: str,
    css: str,
    body: str,
    js: str,
    current: str,
    issue_crumb: bool = False,
) -> str:
    if issue_crumb:
        old_brand = (
            '    <a class="brand" href="https://opencelst.cv" data-home-nav aria-label="OpenCELST 官网">\n'
            '      <span class="logo" role="img" aria-label="OpenCELST"></span>\n'
            '      OpenCELST<span class="sl">/</span><span class="pg">下载</span>\n'
            '    </a>'
        )
        new_brand = (
            '    <div class="brand nav-crumb" aria-label="页面路径">\n'
            '      <a class="brand-home" href="https://opencelst.cv" data-home-nav aria-label="OpenCELST 官网">\n'
            '        <span class="logo" role="img" aria-label="OpenCELST"></span>\n'
            '        <span class="brand-name">OpenCELST</span>\n'
            '      </a>\n'
            '      <span class="sl" aria-hidden="true">/</span>\n'
            f'      <a class="pg crumb-root" id="navPg" href="#/mine">{pg}</a>\n'
            '      <span class="sl crumb-issue-sl" id="navIssueSl" aria-hidden="true" hidden>/</span>\n'
            '      <span class="pg crumb-issue" id="navIssueTitle" hidden></span>\n'
            '    </div>'
        )
        if old_brand not in parts["header"]:
            raise SystemExit("header brand replace failed for issue_crumb")
        header = parts["header"].replace(old_brand, new_brand, 1)
    else:
        header = parts["header"].replace('<span class="pg">下载</span>', f'<span class="pg">{pg}</span>')
        if f'<span class="pg">{pg}</span>' not in header:
            raise SystemExit("header page label replace failed")
    ios_glass_block = ""
    m_ios = re.search(r'<style id="oc-ios-glass">.*?</style>', SRC.read_text(encoding="utf-8"), re.S)
    if m_ios:
        ios_glass_block = m_ios.group(0) + "\n"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta name="theme-color" content="#161618" id="metaTheme">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:type" content="website">
{parts["favicon"]}
{ios_glass_block}{parts["head_script"]}
<meta name="color-scheme" content="dark light" id="metaColorScheme">
<style>
{parts["css_base"]}
{parts["css_foot"]}
{parts["css_toast"]}
{CSS_SHARED_TAIL}
{css}
</style>
</head>
<body>
<div class="bg"><div class="glow a"></div><div class="glow b"></div><div class="noise"></div></div>

{header}

{body}

{footer(current)}

<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script>
(function(){{
'use strict';
{JS_SHARED_HEAD}
{parts["js_common"]}
{js}
}})();
</script>
</body>
</html>
"""


CSP_BASE = (
    "default-src 'none'; script-src 'unsafe-inline'{extra_script}; style-src 'unsafe-inline'; img-src data:; "
    "connect-src https://api.opencelst.cv http://127.0.0.1:* http://localhost:*{extra_connect}; "
    "{frame}base-uri 'none'; form-action 'none'"
)

# ---------------------------------------------------------------------------
# changelog
# ---------------------------------------------------------------------------

CHANGELOG_CSS = r"""
.cl-tools{display:flex;align-items:center;justify-content:space-between;gap:12px;max-width:760px;margin:8px auto 22px;flex-wrap:wrap}
.cl-tools .meta{font-size:13px;color:var(--dim);font-variant-numeric:tabular-nums}
.sw{display:inline-flex;align-items:center;gap:8px;font-size:13px;color:var(--muted);cursor:pointer;user-select:none;min-height:44px}
.sw input{appearance:none;-webkit-appearance:none;width:34px;height:20px;border-radius:99px;background:var(--surface-2);border:1px solid var(--line2);position:relative;cursor:pointer;transition:background .2s}
.sw input::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--muted);transition:transform .2s,background .2s}
.sw input:checked{background:var(--cyan);border-color:transparent}
.sw input:checked::after{transform:translateX(14px);background:#fff}
.cl-scope{max-width:760px;margin:0 auto}
.tl{position:relative;margin:0 auto;padding-left:30px}
.tl::before{content:"";position:absolute;left:7px;top:8px;bottom:8px;width:2px;border-radius:2px;background:linear-gradient(var(--line2),var(--line) 80%,transparent)}
.day{position:relative;margin-bottom:22px;scroll-margin-top:calc(var(--nav-h) + 16px)}
.day::before{content:"";position:absolute;left:-30px;top:22px;width:16px;height:16px;border-radius:50%;background:var(--bg);border:2px solid var(--line2);box-sizing:border-box}
.day.new::before{border:0;background:var(--grad);box-shadow:0 0 0 4px color-mix(in srgb,var(--cyan) 18%,transparent)}
.day-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.day-head h2{font-size:18px;font-weight:650;font-variant-numeric:tabular-nums}
.day-head h2 a{color:inherit}
.grp+.grp{margin-top:14px}
.grp h3{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--muted);letter-spacing:.04em;margin-bottom:6px}
.grp h3 .ic{width:22px;height:22px;border-radius:7px;display:grid;place-items:center;font-size:12px;background:var(--surface-2)}
.grp ul{list-style:none;display:grid;gap:6px}
.grp li{position:relative;padding-left:16px;font-size:15px;line-height:1.6}
.grp li::before{content:"";position:absolute;left:3px;top:.72em;width:5px;height:5px;border-radius:50%;background:var(--dim)}
.grp li .raw{display:none;font:12px var(--mono);color:var(--dim);margin-top:2px;word-break:break-word}
.show-raw .grp li .raw{display:block}
.more{display:flex;justify-content:center;margin-top:14px}
.more .btn{min-height:44px;padding:0 22px;gap:8px}
.more .btn .chev-btn{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;transition:transform .24s cubic-bezier(.22,1,.36,1)}
.more .btn[aria-expanded=true] .chev-btn{transform:rotate(180deg)}
.archive{margin-top:16px;display:grid;gap:10px}
.archive[hidden]{display:none}
.archive-mode-hint{font-size:12.5px;color:var(--dim);text-align:center;margin-bottom:4px;font-variant-numeric:tabular-nums}
.arc-list{display:grid;gap:10px}
.arc-card{border:1px solid var(--glass-border);border-radius:20px;background:var(--surface);backdrop-filter:saturate(180%) blur(24px);-webkit-backdrop-filter:saturate(180%) blur(24px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 10px 26px -18px rgba(0,0,0,.28);overflow:hidden;scroll-margin-top:calc(var(--nav-h) + 16px);transition:border-color .2s,background .2s}
.arc-card.arc-nested{border-radius:16px;background:var(--surface-2);backdrop-filter:none;-webkit-backdrop-filter:none;box-shadow:inset 0 1px 0 var(--glass-sheen)}
.arc-card.arc-open{border-color:color-mix(in srgb,var(--blue) 42%,var(--glass-border))}
.arc-head{width:100%;min-height:52px;padding:12px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px;background:transparent;border:0;color:var(--text);text-align:left;cursor:pointer;font:inherit;transition:transform .18s cubic-bezier(.34,1.56,.64,1),background .2s}
.arc-head:active{transform:scale(.985)}
.arc-title-wrap{display:flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap}
.arc-title{font-size:16px;font-weight:650;font-variant-numeric:tabular-nums;color:var(--text)}
.arc-card.arc-nested .arc-title{font-size:15px}
.arc-meta{display:flex;align-items:center;gap:8px;flex:none}
.arc-count{font-size:12.5px;color:var(--dim);font-variant-numeric:tabular-nums;white-space:nowrap}
.arc-chev{width:18px;height:18px;flex:none;fill:none;stroke:var(--dim);stroke-width:2.1;stroke-linecap:round;stroke-linejoin:round;transition:transform .24s cubic-bezier(.22,1,.36,1),stroke .2s}
.arc-card.arc-open > .arc-head > .arc-meta > .arc-chev{transform:rotate(90deg);stroke:var(--blue)}
.arc-body{padding:0 16px 16px;border-top:1px solid var(--line)}
.arc-body[hidden]{display:none}
.arc-body > .grp:first-child,.arc-body > .arc-list:first-child{margin-top:14px}
.err{text-align:center;padding:32px 0;color:var(--muted)}
.err .btn{margin-top:12px}
@media (prefers-reduced-transparency:reduce){.arc-card{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}}
@media (prefers-reduced-motion:reduce){.arc-chev,.more .btn .chev-btn,.arc-head{transition:none}.arc-head:active{transform:none}}
@media (max-width:720px){.tl{padding-left:24px}.tl::before{left:5px}.day::before{left:-24px;width:14px;height:14px;top:20px}.grp li{font-size:14.5px}.arc-head{padding:12px 14px}.arc-body{padding:0 14px 14px}}
"""

CHANGELOG_BODY = r"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">Changelog</span>
      <h1><span class="grad">更新日志</span></h1>
      <p class="lead">OpenCELST 的每一次改进都记录在这里。</p>
      <div style="margin-top:22px"><a class="btn btn-primary" href="https://opencelst.cv/download"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg>下载最新版</a></div>
    </section>
    <div class="notice" id="stale" hidden>暂时连不上数据源，下面显示的可能不是最新内容。</div>
    <div class="cl-tools">
      <span class="meta" id="meta">正在加载…</span>
      <label class="sw"><input type="checkbox" id="rawToggle">显示开发者原文</label>
    </div>
    <div class="card narrow" id="loading"><span class="skel" style="width:30%"></span><span class="skel"></span><span class="skel" style="width:80%"></span><span class="skel" style="width:60%"></span></div>
    <div class="cl-scope" id="clScope">
      <div class="tl" id="tl" aria-live="polite"></div>
      <div class="archive" id="earlierWrap" hidden></div>
    </div>
    <div class="more"><button class="btn btn-ghost" id="moreBtn" type="button" aria-expanded="false" aria-controls="earlierWrap" hidden><span id="moreBtnLabel">加载更早的记录</span><svg class="chev-btn" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button></div>
  </div>
</main>"""

CHANGELOG_JS = r"""
var ICON = { feature:'✨', fix:'🛠', improve:'⚡', papers:'📚' };
var CHEV_SVG = '<svg class="arc-chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
var tl = $('tl'), earlierWrap = $('earlierWrap'), clScope = $('clScope'), moreBtn = $('moreBtn'), moreBtnLabel = $('moreBtnLabel');
var allDays = [], earlierDays = [], earlierLoaded = false, archiveOpen = false, archiveMode = 'day';
var apiEarliest = '', apiLatest = '';

function parseYmd(s){
  var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ''));
  return m ? { y:+m[1], m:+m[2], d:+m[3] } : null;
}
function pad2(n){ return n < 10 ? ('0' + n) : String(n); }
function daysInMonth(y, m){ return new Date(Date.UTC(y, m, 0)).getUTCDate(); }
function addCalendarMonths(ymd, months){
  var p = parseYmd(ymd);
  if (!p) return '';
  var total = (p.y * 12 + (p.m - 1)) + months;
  var ny = Math.floor(total / 12);
  var nm = (total % 12) + 1;
  var nd = Math.min(p.d, daysInMonth(ny, nm));
  return ny + '-' + pad2(nm) + '-' + pad2(nd);
}
function computeArchiveMode(earliestYmd, refYmd){
  if (!parseYmd(earliestYmd) || !parseYmd(refYmd)) return 'day';
  if (refYmd >= addCalendarMonths(earliestYmd, 24)) return 'year';
  if (refYmd >= addCalendarMonths(earliestYmd, 3)) return 'month';
  return 'day';
}
function todayYmd(){
  try {
    var parts = new Intl.DateTimeFormat('en-CA', { timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit' }).formatToParts(new Date());
    var map = {};
    parts.forEach(function(pt){ map[pt.type] = pt.value; });
    if (map.year && map.month && map.day) return map.year + '-' + map.month + '-' + map.day;
  } catch (e) {}
  var now = new Date();
  return now.getFullYear() + '-' + pad2(now.getMonth() + 1) + '-' + pad2(now.getDate());
}
function dateZh(d){ var p = d.split('-'); return p.length === 3 ? (p[0] + ' 年 ' + (+p[1]) + ' 月 ' + (+p[2]) + ' 日') : d; }
function monthZh(ym){ var p = ym.split('-'); return p.length === 2 ? (p[0] + ' 年 ' + (+p[1]) + ' 月') : ym; }
function yearZh(y){ return y + ' 年'; }
function countDayItems(d){
  var n = 0;
  (d.groups || []).forEach(function(g){ n += (g.items || []).length; });
  return n;
}
function badgeHtml(d, isToday){
  if (isToday && d.released === false) return '<span class="pill wait"><i></i>今日 · 即将发布</span>';
  if (isToday && d.released === true) return '<span class="pill ok"><i></i>今日 · 已包含在最新安装包</span>';
  if (isToday) return '<span class="pill info"><i></i>今日</span>';
  return d.released === false ? '<span class="pill wait"><i></i>即将发布</span>'
       : d.released === true ? '<span class="pill ok"><i></i>已包含在最新安装包</span>' : '';
}
function dayGroupsHtml(d){
  var html = '';
  (d.groups || []).forEach(function(g){
    html += '<div class="grp"><h3><span class="ic" aria-hidden="true">' + (ICON[g.category] || '•') + '</span>' + esc(g.label) + '</h3><ul>';
    (g.items || []).forEach(function(it){
      html += '<li>' + esc(it.text) + (it.source !== 'raw' ? '<div class="raw">' + esc((it.scopes && it.scopes.length ? '[' + it.scopes.join(',') + '] ' : '') + it.raw) + '</div>' : '') + '</li>';
    });
    html += '</ul></div>';
  });
  return html;
}
function renderPrimaryDay(d, isToday){
  tl.innerHTML =
    '<section class="day new" id="' + esc(d.date) + '">' +
      '<div class="day-head"><h2><a href="#' + esc(d.date) + '">' + esc(dateZh(d.date)) + '</a></h2>' + badgeHtml(d, isToday) + '</div>' +
      '<div class="card">' + dayGroupsHtml(d) + '</div>' +
    '</section>';
}
function renderDayCardHtml(d, nested){
  var cnt = countDayItems(d);
  var badge = d.released === false ? '<span class="pill wait"><i></i>待发布</span>'
            : d.released === true ? '<span class="pill ok"><i></i>已发布</span>' : '';
  return '<div class="arc-card' + (nested ? ' arc-nested' : '') + '" data-level="day" data-key="' + esc(d.date) + '" id="' + esc(d.date) + '">' +
    '<button class="arc-head" type="button" aria-expanded="false">' +
      '<span class="arc-title-wrap"><span class="arc-title">' + esc(dateZh(d.date)) + '</span>' + badge + '</span>' +
      '<span class="arc-meta"><span class="arc-count">' + cnt + ' 项更新</span>' + CHEV_SVG + '</span>' +
    '</button>' +
    '<div class="arc-body" hidden>' + dayGroupsHtml(d) + '</div>' +
  '</div>';
}
function groupByMonth(days){
  var map = {}, order = [];
  days.forEach(function(d){
    var ym = String(d.date || '').slice(0, 7);
    if (!map[ym]) { map[ym] = []; order.push(ym); }
    map[ym].push(d);
  });
  return order.map(function(ym){ return { key: ym, days: map[ym] }; });
}
function groupByYear(days){
  var map = {}, order = [];
  days.forEach(function(d){
    var y = String(d.date || '').slice(0, 4);
    if (!map[y]) { map[y] = []; order.push(y); }
    map[y].push(d);
  });
  return order.map(function(y){ return { key: y, months: groupByMonth(map[y]) }; });
}
function renderMonthCardHtml(m, nested){
  var totalItems = 0;
  m.days.forEach(function(d){ totalItems += countDayItems(d); });
  var inner = '<div class="arc-list">' + m.days.map(function(d){ return renderDayCardHtml(d, true); }).join('') + '</div>';
  return '<div class="arc-card' + (nested ? ' arc-nested' : '') + '" data-level="month" data-key="' + esc(m.key) + '">' +
    '<button class="arc-head" type="button" aria-expanded="false">' +
      '<span class="arc-title-wrap"><span class="arc-title">' + esc(monthZh(m.key)) + '</span></span>' +
      '<span class="arc-meta"><span class="arc-count">' + m.days.length + ' 天 · ' + totalItems + ' 项</span>' + CHEV_SVG + '</span>' +
    '</button>' +
    '<div class="arc-body" hidden>' + inner + '</div>' +
  '</div>';
}
function renderYearCardHtml(yObj){
  var totalDays = 0, totalItems = 0;
  yObj.months.forEach(function(m){
    totalDays += m.days.length;
    m.days.forEach(function(d){ totalItems += countDayItems(d); });
  });
  var inner = '<div class="arc-list">' + yObj.months.map(function(m){ return renderMonthCardHtml(m, true); }).join('') + '</div>';
  return '<div class="arc-card" data-level="year" data-key="' + esc(yObj.key) + '">' +
    '<button class="arc-head" type="button" aria-expanded="false">' +
      '<span class="arc-title-wrap"><span class="arc-title">' + esc(yearZh(yObj.key)) + '</span></span>' +
      '<span class="arc-meta"><span class="arc-count">' + yObj.months.length + ' 个月 · ' + totalDays + ' 天 · ' + totalItems + ' 项</span>' + CHEV_SVG + '</span>' +
    '</button>' +
    '<div class="arc-body" hidden>' + inner + '</div>' +
  '</div>';
}
function renderArchive(){
  if (!earlierDays.length) {
    earlierWrap.innerHTML = '';
    earlierWrap.hidden = true;
    moreBtn.hidden = true;
    return;
  }
  var earliest = apiEarliest || allDays[allDays.length - 1].date;
  var latest = apiLatest || allDays[0].date;
  var today = todayYmd();
  var ref = today > latest ? today : latest;
  archiveMode = computeArchiveMode(earliest, ref);
  var hint = '';
  var bodyHtml = '';
  if (archiveMode === 'year') {
    hint = '历史跨度已满两年 · 按年 → 月 → 日折叠归档';
    bodyHtml = '<div class="arc-list">' + groupByYear(earlierDays).map(renderYearCardHtml).join('') + '</div>';
  } else if (archiveMode === 'month') {
    hint = '历史跨度已满三个月 · 按月 → 日折叠归档';
    bodyHtml = '<div class="arc-list">' + groupByMonth(earlierDays).map(function(m){ return renderMonthCardHtml(m, false); }).join('') + '</div>';
  } else {
    hint = '共 ' + earlierDays.length + ' 天历史记录 · 点击日期展开';
    bodyHtml = '<div class="arc-list">' + earlierDays.map(function(d){ return renderDayCardHtml(d, false); }).join('') + '</div>';
  }
  earlierWrap.innerHTML = '<div class="archive-mode-hint">' + esc(hint) + '</div>' + bodyHtml;
  earlierWrap.hidden = !archiveOpen;
  earlierLoaded = true;
  moreBtn.hidden = false;
  syncMoreBtn();
}
function syncMoreBtn(){
  moreBtn.setAttribute('aria-expanded', archiveOpen ? 'true' : 'false');
  moreBtnLabel.textContent = archiveOpen ? '收起更早的记录' : '加载更早的记录';
}
function collapseCard(card){
  card.classList.remove('arc-open');
  var head = card.querySelector(':scope > .arc-head');
  var body = card.querySelector(':scope > .arc-body');
  if (head) head.setAttribute('aria-expanded', 'false');
  if (body) body.hidden = true;
  // Also collapse nested open cards inside
  card.querySelectorAll('.arc-card.arc-open').forEach(function(sub){
    sub.classList.remove('arc-open');
    var sh = sub.querySelector(':scope > .arc-head');
    var sb = sub.querySelector(':scope > .arc-body');
    if (sh) sh.setAttribute('aria-expanded', 'false');
    if (sb) sb.hidden = true;
  });
}
function expandCard(card){
  // Accordion: collapse sibling cards in the same .arc-list
  var list = card.parentElement;
  if (list) {
    Array.prototype.forEach.call(list.children, function(sib){
      if (sib !== card && sib.classList && sib.classList.contains('arc-card') && sib.classList.contains('arc-open')) {
        collapseCard(sib);
      }
    });
  }
  card.classList.add('arc-open');
  var head = card.querySelector(':scope > .arc-head');
  var body = card.querySelector(':scope > .arc-body');
  if (head) head.setAttribute('aria-expanded', 'true');
  if (body) body.hidden = false;
}
earlierWrap.addEventListener('click', function(e){
  var head = e.target && e.target.closest ? e.target.closest('.arc-head') : null;
  if (!head || !earlierWrap.contains(head)) return;
  var card = head.parentElement;
  if (!card || !card.classList.contains('arc-card')) return;
  if (card.classList.contains('arc-open')) collapseCard(card);
  else expandCard(card);
});
function openHashTarget(){
  if (location.hash.length <= 1) return;
  var key = decodeURIComponent(location.hash.slice(1));
  if (!allDays.length) return;
  if (allDays[0].date === key) {
    var topEl = document.getElementById(key);
    if (topEl) topEl.scrollIntoView({ block:'start', behavior: reduce ? 'auto' : 'smooth' });
    return;
  }
  var match = earlierDays.filter(function(d){ return d.date === key; })[0];
  if (!match) return;
  if (!earlierLoaded) renderArchive();
  archiveOpen = true;
  earlierWrap.hidden = false;
  syncMoreBtn();
  var dayCard = earlierWrap.querySelector('.arc-card[data-level="day"][data-key="' + key + '"]');
  if (!dayCard) return;
  var chain = [];
  var cur = dayCard;
  while (cur && earlierWrap.contains(cur)) {
    if (cur.classList && cur.classList.contains('arc-card')) chain.unshift(cur);
    cur = cur.parentElement;
  }
  chain.forEach(expandCard);
  dayCard.scrollIntoView({ block:'start', behavior: reduce ? 'auto' : 'smooth' });
}
moreBtn.addEventListener('click', function(){
  if (!earlierDays.length) return;
  if (!earlierLoaded) renderArchive();
  archiveOpen = !archiveOpen;
  earlierWrap.hidden = !archiveOpen;
  syncMoreBtn();
  if (archiveOpen) {
    earlierWrap.scrollIntoView({ block:'nearest', behavior: reduce ? 'auto' : 'smooth' });
  }
});
async function load(){
  moreBtn.disabled = true;
  try {
    var j = await api('/api/community/changelog?days=3650');
    $('loading').hidden = true;
    $('stale').hidden = !j.stale;
    allDays = Array.isArray(j.days) ? j.days : [];
    apiEarliest = j.earliest_date || (allDays.length ? allDays[allDays.length - 1].date : '');
    apiLatest = j.latest_date || (allDays.length ? allDays[0].date : '');
    if (!allDays.length) {
      tl.innerHTML = '<div class="empty">还没有可展示的更新记录。</div>';
      earlierWrap.hidden = true;
      moreBtn.hidden = true;
    } else {
      var today = todayYmd();
      renderPrimaryDay(allDays[0], allDays[0].date === today);
      earlierDays = allDays.slice(1);
      archiveOpen = false;
      earlierLoaded = false;
      if (earlierDays.length) {
        earlierWrap.hidden = true;
        moreBtn.hidden = false;
        syncMoreBtn();
      } else {
        earlierWrap.hidden = true;
        moreBtn.hidden = true;
      }
      openHashTarget();
    }
    var meta = j.updated_at ? ('更新于 ' + fmtDate(j.updated_at)) : '';
    if (j.rewrite_pending) meta += (meta ? ' · ' : '') + j.rewrite_pending + ' 条正在整理成中文';
    $('meta').textContent = meta;
  } catch (e) {
    $('loading').hidden = true;
    tl.innerHTML = '<div class="err">加载失败：' + esc(e.message) + '<br><button class="btn btn-ghost btn-sm" type="button" id="retry">重试</button></div>';
    $('retry').addEventListener('click', function(){ tl.innerHTML = ''; $('loading').hidden = false; load(); });
    $('meta').textContent = '';
    moreBtn.hidden = true;
  } finally { moreBtn.disabled = false; }
}
var rawT = $('rawToggle');
try { rawT.checked = localStorage.getItem('oc-cl-raw') === '1'; } catch (e) {}
function applyRaw(){ clScope.classList.toggle('show-raw', rawT.checked); try { localStorage.setItem('oc-cl-raw', rawT.checked ? '1' : '0'); } catch (e) {} }
rawT.addEventListener('change', applyRaw); applyRaw();
addEventListener('hashchange', openHashTarget);
load();
"""

# ---------------------------------------------------------------------------
# login / signup / issue auth-gate（统一账号入口 + 无绕过门禁）
# ---------------------------------------------------------------------------

AUTH_CSS = r"""
[hidden]{display:none !important}
.auth-wrap{max-width:460px;margin:12px auto 0}
.auth-card{padding:28px 24px;border-radius:28px;border:1px solid var(--glass-border);background:var(--surface);backdrop-filter:saturate(180%) blur(30px);-webkit-backdrop-filter:saturate(180%) blur(30px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 20px 54px -22px rgba(0,0,0,.38)}
.auth-card h2{font-size:21px;font-weight:700;letter-spacing:-.01em;margin-bottom:6px;text-align:center}
.auth-sub{font-size:13.5px;color:var(--muted);text-align:center;margin-bottom:20px;line-height:1.55}
.auth-checking{display:grid;gap:12px;justify-items:center;text-align:center;padding:12px 0}
.auth-checking[hidden],.auth-form[hidden],.auth-hv-gate[hidden],.auth-row[hidden]{display:none !important}
.auth-form{display:grid;gap:14px}
.auth-field label{display:flex;align-items:center;justify-content:space-between;font-size:13px;font-weight:600;margin-bottom:6px;color:var(--text)}
.auth-field label small{font-weight:400;color:var(--dim)}
.auth-input{width:100%;height:46px;padding:0 14px;font:inherit;font-size:15px;color:var(--text);background:var(--bg2);border:1px solid var(--line2);border-radius:14px;transition:border-color .18s,background .18s;-webkit-tap-highlight-color:transparent;outline:none}
.auth-input:focus,.auth-input:focus-visible{outline:none;border-color:var(--blue)}
.auth-row{display:flex;gap:8px;align-items:center}
.auth-row .auth-input{flex:1;min-width:0}
.auth-code-btn{flex:none;height:46px;padding:0 14px;border-radius:14px;border:1px solid var(--glass-border);background:var(--surface-2);color:var(--blue);font:600 13px inherit;font-variant-numeric:tabular-nums;cursor:pointer;white-space:nowrap;-webkit-tap-highlight-color:transparent;outline:none;transition:transform .16s cubic-bezier(.34,1.56,.64,1),opacity .18s}
.auth-code-btn:disabled{opacity:.55;cursor:not-allowed;color:var(--dim)}
.auth-code-btn:active:not(:disabled){transform:scale(.96)}
.auth-submit{width:100%;height:48px;border-radius:999px;font-size:15.5px;font-weight:600;margin-top:4px;-webkit-tap-highlight-color:transparent;outline:none}
.auth-err{min-height:18px;font-size:13px;color:var(--red);line-height:1.45;text-align:center}
.auth-err:empty{display:none}
.auth-links{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:16px;padding-top:16px;border-top:1px solid var(--line);font-size:13.5px;color:var(--muted)}
.auth-links a,.auth-link-btn{color:var(--blue);font-weight:600;background:transparent;border:0;font-size:13.5px;padding:6px 4px;cursor:pointer;-webkit-tap-highlight-color:transparent;outline:none}
.auth-opt{padding:14px;border-radius:18px;background:color-mix(in srgb,var(--surface-2) 65%,transparent);border:1px solid var(--line);display:grid;gap:10px}
.auth-opt-head{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:13px;font-weight:600}
.auth-opt-head span{font-size:12px;font-weight:500;color:var(--orange)}
.auth-opt-note{font-size:12px;color:var(--muted);line-height:1.5}
.auth-active{display:grid;gap:14px;text-align:center}
.auth-active[hidden]{display:none}
.auth-avatar{width:64px;height:64px;margin:0 auto;border-radius:18px;display:grid;place-items:center;font-size:26px;font-weight:700;color:#fff;background:var(--grad);overflow:hidden;box-shadow:0 10px 26px -10px var(--pri-shadow)}
.auth-avatar img{width:100%;height:100%;object-fit:cover;display:block}
.auth-uid{font:500 13px var(--mono);color:var(--muted);font-variant-numeric:tabular-nums}
.auth-active-btns{display:grid;gap:10px;margin-top:4px}
.auth-active-btns .btn{width:100%;height:46px;border-radius:999px;justify-content:center}
.auth-reset{display:grid;gap:12px}
.auth-reset[hidden]{display:none}
.hp{position:absolute!important;left:-9999px!important;width:1px;height:1px;overflow:hidden}
#ts{min-height:0;display:flex;justify-content:center}
.auth-captcha-row{display:flex;gap:8px;align-items:center}
.auth-captcha-row .auth-input{flex:1;min-width:0;text-transform:uppercase;letter-spacing:.18em;font-variant-numeric:tabular-nums;font-weight:600;text-align:center}
.auth-captcha-box{position:relative;flex:none;width:140px;height:48px;box-sizing:border-box;padding:0;border-radius:14px;border:1px solid var(--glass-border);background:#eaf0f8;overflow:hidden;user-select:none;-webkit-user-select:none}
html[data-theme=dark] .auth-captcha-box{background:#1f242e}
.auth-captcha-box img{width:100%;height:100%;display:block;object-fit:contain;pointer-events:none;user-select:none;-webkit-user-select:none}
.auth-captcha-box.is-loading img{opacity:.35}
.auth-hv-gate{display:grid;gap:14px}
.auth-hv-gate h2{margin:0;font-size:20px}
.hv-box{padding:12px 14px;border-radius:18px;border:1px solid var(--glass-border);background:color-mix(in srgb,var(--surface-2) 72%,transparent);display:grid;gap:9px;transition:border-color .2s,background .2s}
.hv-box.is-ok{border-color:color-mix(in srgb,var(--green,#34c759) 55%,transparent);background:color-mix(in srgb,var(--green,#34c759) 9%,transparent)}
.hv-box.is-err{border-color:color-mix(in srgb,var(--red) 62%,transparent)}
.hv-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
.hv-title{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;color:var(--text)}
.hv-badge{padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;background:color-mix(in srgb,var(--blue) 14%,transparent);color:var(--blue);font-variant-numeric:tabular-nums}
.hv-box.is-ok .hv-badge{background:color-mix(in srgb,var(--green,#34c759) 18%,transparent);color:var(--green,#248a3d)}
.hv-head-right{display:inline-flex;align-items:center;gap:6px}
.hv-refresh{width:28px;height:28px;border-radius:999px;border:1px solid var(--line);background:transparent;color:var(--muted);display:inline-grid;place-items:center;cursor:pointer;-webkit-tap-highlight-color:transparent;outline:none;font-size:14px;line-height:1}
.hv-refresh:hover{color:var(--blue);border-color:var(--blue)}
.hv-track{position:relative;height:46px;border-radius:999px;border:1px solid var(--glass-border);background:var(--bg2);overflow:hidden;touch-action:none;user-select:none;-webkit-user-select:none}
.hv-fill{position:absolute;top:0;bottom:0;left:0;width:0;border-radius:999px;background:linear-gradient(90deg,color-mix(in srgb,var(--blue) 22%,transparent),color-mix(in srgb,var(--blue) 38%,transparent));pointer-events:none}
.hv-box.is-ok .hv-fill{background:linear-gradient(90deg,color-mix(in srgb,var(--green,#34c759) 24%,transparent),color-mix(in srgb,var(--green,#34c759) 42%,transparent))}
.hv-target{position:absolute;top:3px;bottom:3px;width:44px;border-radius:999px;border:1.5px dashed color-mix(in srgb,var(--blue) 78%,transparent);background:color-mix(in srgb,var(--blue) 14%,transparent);pointer-events:none;box-sizing:border-box}
.hv-box.is-ok .hv-target{border-color:color-mix(in srgb,var(--green,#34c759) 85%,transparent);border-style:solid;background:color-mix(in srgb,var(--green,#34c759) 18%,transparent)}
.hv-label{position:absolute;inset:0;display:grid;place-items:center;font-size:12.5px;font-weight:500;color:var(--muted);pointer-events:none;padding:0 52px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hv-box.is-ok .hv-label{color:var(--green,#248a3d);font-weight:600}
.hv-thumb{position:absolute;top:1px;left:1px;width:42px;height:42px;border-radius:999px;border:1px solid var(--glass-border);background:var(--surface);backdrop-filter:saturate(180%) blur(18px);-webkit-backdrop-filter:saturate(180%) blur(18px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 6px 16px -6px rgba(0,0,0,.35);display:grid;place-items:center;font-size:16px;font-weight:700;color:var(--blue);cursor:grab;-webkit-tap-highlight-color:transparent;outline:none;touch-action:none}
.hv-thumb:active{cursor:grabbing}
.hv-box.is-ok .hv-thumb{color:#fff;background:var(--green,#34c759);border-color:transparent;cursor:default}
.hv-msg{font-size:12px;line-height:1.4;color:var(--muted);min-height:16px}
.hv-msg.is-err{color:var(--red)}
.hv-msg.is-ok{color:var(--green,#248a3d)}
.hv-msg:empty{display:none}
.oc-hv-modal{width:min(380px,100%);border-radius:26px;overflow:hidden;background:var(--surface-2);border:1px solid var(--glass-border);backdrop-filter:saturate(180%) blur(36px);-webkit-backdrop-filter:saturate(180%) blur(36px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 26px 68px -20px rgba(0,0,0,.5)}
.oc-hv-body{padding:22px 20px 16px;display:grid;gap:12px;text-align:center}
.oc-hv-body h3{font-size:17.5px;font-weight:700;color:var(--text)}
.oc-hv-body p{font-size:13px;line-height:1.55;color:var(--muted)}
.oc-hv-ts{display:flex;justify-content:center;min-height:0}
.oc-hv-acts{padding:0 16px 16px;display:grid}
.oc-hv-cancel{min-height:44px;border-radius:999px;border:1px solid var(--glass-border);background:color-mix(in srgb,var(--surface) 75%,transparent);color:var(--text);font:600 14.5px inherit;cursor:pointer;-webkit-tap-highlight-color:transparent;outline:none}
.oc-hv-cancel:active{transform:scale(.97)}
.hv-shake{animation:hvShake .28s ease}
@keyframes hvShake{0%,100%{transform:translateX(0)}25%{transform:translateX(-6px)}75%{transform:translateX(6px)}}
@media (prefers-reduced-transparency:reduce){.hv-box,.hv-thumb,.oc-hv-modal{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}}
@media (prefers-reduced-motion:reduce){.hv-shake{animation:none}.oc-hv-cancel:active{transform:none}}
.oc-alert-bg{position:fixed;inset:0;z-index:200;display:grid;place-items:center;padding:24px;background:rgba(0,0,0,.44);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
html[data-theme=light] .oc-alert-bg{background:rgba(0,0,0,.28)}
.oc-alert-bg[hidden]{display:none}
.oc-alert{width:min(330px,100%);border-radius:22px;overflow:hidden;background:var(--surface-2);border:1px solid var(--glass-border);backdrop-filter:saturate(180%) blur(34px);-webkit-backdrop-filter:saturate(180%) blur(34px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 24px 60px -18px rgba(0,0,0,.45);text-align:center}
.oc-alert-body{padding:22px 18px 18px}
.oc-alert-body h3{font-size:17px;font-weight:650;line-height:1.35;color:var(--text)}
.oc-alert-body p{font-size:13.5px;line-height:1.6;color:var(--muted);margin-top:8px;word-break:break-word}
.oc-alert-acts{display:grid;grid-template-columns:1fr 1fr;border-top:1px solid var(--line)}
.oc-alert-btn{min-height:48px;padding:0 12px;border:0;background:transparent;font:inherit;font-size:15.5px;cursor:pointer;-webkit-tap-highlight-color:transparent;outline:none}
.oc-alert-btn+.oc-alert-btn{border-left:1px solid var(--line)}
.oc-alert-btn.cancel{color:var(--blue);font-weight:600}
.oc-alert-btn.danger{color:var(--red);font-weight:600}
.auth-gate-box{max-width:420px;margin:64px auto;text-align:center;padding:36px 24px}
.auth-spin{width:34px;height:34px;margin:0 auto 16px;border-radius:50%;border:3px solid var(--line2);border-top-color:var(--blue);animation:ocSpin .85s linear infinite}
@keyframes ocSpin{to{transform:rotate(360deg)}}
@media (prefers-reduced-transparency:reduce){.auth-card,.oc-alert{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}}
@media (prefers-reduced-motion:reduce){.auth-spin{animation:none}.auth-code-btn:active:not(:disabled){transform:none}}
@media (max-width:720px){.auth-card{padding:22px 18px;border-radius:24px}}
.client-banner{display:flex;align-items:center;gap:12px;margin:0 0 14px;padding:12px 12px 12px 14px;border-radius:20px;background:var(--glass-regular,rgba(255,255,255,.72));-webkit-backdrop-filter:saturate(180%) blur(24px);backdrop-filter:saturate(180%) blur(24px);border:.75px solid var(--line2,rgba(0,0,0,.09));box-shadow:0 8px 24px rgba(0,0,0,.08),inset 0 .75px 0 rgba(255,255,255,.55);-webkit-tap-highlight-color:transparent;outline:none}
.client-banner[hidden]{display:none!important}
html[data-theme=dark] .client-banner{background:rgba(28,28,32,.74);border-color:rgba(255,255,255,.12);box-shadow:0 10px 28px rgba(0,0,0,.35),inset 0 .75px 0 rgba(255,255,255,.14)}
.client-banner-ico{width:38px;height:38px;border-radius:11px;flex:none;display:grid;place-items:center;background:linear-gradient(135deg,#007AFF,#5856D6);color:#fff;font-size:16px;font-weight:700;box-shadow:0 4px 12px rgba(0,122,255,.28)}
.client-banner-ico img{width:100%;height:100%;border-radius:11px;object-fit:cover;display:block}
.client-banner-copy{flex:1;min-width:0}
.client-banner-title{font-size:14px;font-weight:700;line-height:1.3;color:var(--text);margin:0}
.client-banner-sub{font-size:12px;line-height:1.4;color:var(--muted);margin:2px 0 0}
.client-banner-actions{display:flex;align-items:center;gap:4px;flex:none}
.client-banner-dl{display:inline-flex;align-items:center;justify-content:center;min-height:36px;padding:0 14px;border-radius:999px;background:linear-gradient(180deg,#1A8CFF,#007AFF);color:#fff;font-size:13px;font-weight:600;text-decoration:none;box-shadow:0 4px 14px rgba(0,122,255,.32);transition:transform .16s ease;-webkit-tap-highlight-color:transparent;outline:none}
.client-banner-dl:active{transform:scale(.96)}
.client-banner-close{width:44px;height:44px;border:0;border-radius:999px;background:transparent;color:var(--muted);display:grid;place-items:center;font-size:20px;line-height:1;cursor:pointer;padding:0;-webkit-tap-highlight-color:transparent;outline:none}
.client-banner-close:hover{background:var(--fill,rgba(120,120,128,.14));color:var(--text)}
.client-banner-close:active{transform:scale(.94)}
@media (max-width:480px){.client-banner{gap:10px;padding:10px 8px 10px 12px}.client-banner-sub{display:none}}
"""

AUTH_JS_HELPERS = r"""
var DEFAULT_NEXT = 'https://app.opencelst.cv/';
function safeNextUrl(raw){
  try {
    var u = new URL(raw || DEFAULT_NEXT, location.href);
    var host = u.hostname.toLowerCase();
    var p = (u.pathname || '/').replace(/\/+$/, '') || '/';
    var isAuthPath = (p === '/login' || p === '/login/index.html' || p === '/signup' || p === '/signup/index.html');
    if (u.protocol === 'https:' && (host === 'opencelst.cv' || host.endsWith('.opencelst.cv'))) {
      if (host !== 'login.opencelst.cv' && host !== 'signup.opencelst.cv' && !(host === 'app.opencelst.cv' && isAuthPath)) {
        return u.toString();
      }
    }
    if ((u.protocol === 'http:' || u.protocol === 'https:') && (host === 'localhost' || host === '127.0.0.1')) {
      if (!isAuthPath) return u.toString();
    }
  } catch (e) {}
  return DEFAULT_NEXT;
}
var NEXT_URL = safeNextUrl(new URLSearchParams(location.search).get('next'));
function withNext(base){
  return base + '?next=' + encodeURIComponent(NEXT_URL);
}
var CLIENT_BANNER_DISMISS_KEY = 'oc_client_banner_dismissed_v1';
function isClientBannerDismissed(){
  try { return sessionStorage.getItem(CLIENT_BANNER_DISMISS_KEY) === '1'; } catch (e) { return false; }
}
function syncClientBanner(isLoggedIn){
  var el = document.getElementById('clientAppBanner');
  if (!el) return;
  if (isLoggedIn || isClientBannerDismissed()) {
    el.hidden = true;
  } else {
    el.hidden = false;
  }
}
(function initClientBanner(){
  var btn = document.getElementById('dismissClientBanner');
  if (btn) {
    btn.addEventListener('click', function(){
      try { sessionStorage.setItem(CLIENT_BANNER_DISMISS_KEY, '1'); } catch (e) {}
      syncClientBanner(true);
    });
  }
  var hasHint = false;
  try { hasHint = /(?:^|;\s*)oc_auth_hint=1(?:;|$)/.test(document.cookie || ''); } catch (e) {}
  if (!hasHint) syncClientBanner(false);
})();
function broadcastAuth(type, userId){
  try {
    if (typeof BroadcastChannel !== 'undefined') {
      var bc = new BroadcastChannel('oc-auth');
      bc.postMessage({ type: type, userId: userId || '', at: Date.now() });
      bc.close();
    }
  } catch (e) {}
  try {
    localStorage.setItem('oc_auth_event', JSON.stringify({ type: type, userId: userId || '', at: Date.now() }));
  } catch (e) {}
}
function leadingZeroBits(bytes){
  var n = 0;
  for (var i = 0; i < bytes.length; i++) {
    var b = bytes[i];
    if (b === 0) { n += 8; }
    else {
      for (var bit = 7; bit >= 0; bit--) {
        if ((b >> bit) & 1) return n;
        n++;
      }
    }
  }
  return n;
}
async function solvePow(challenge, difficulty){
  var enc = new TextEncoder();
  var nonce = 0;
  while (true) {
    var cand = String(nonce);
    var buf = await crypto.subtle.digest('SHA-256', enc.encode(challenge + ':' + cand));
    if (leadingZeroBits(new Uint8Array(buf)) >= difficulty) return cand;
    nonce++;
    if ((nonce & 1023) === 0) await new Promise(function(r){ setTimeout(r, 0); });
  }
}
function renderAvatarNode(el, user){
  el.innerHTML = '';
  if (user && user.avatar_url) {
    var img = document.createElement('img');
    img.src = user.avatar_url;
    img.alt = user.username || '头像';
    img.onerror = function(){ el.textContent = (user.avatar_initial || 'O'); };
    el.appendChild(img);
  } else {
    el.textContent = (user && user.avatar_initial) || 'O';
  }
}
function otpStorageKey(storageKey, email){
  var base = 'oc_otp_cd_' + (storageKey || '');
  var em = (email || '').trim().toLowerCase();
  return em ? (base + '|' + em) : base;
}
function isNoCooldownOtpError(ex){
  if (!ex) return false;
  if (ex.status === 409 || ex.status === 403) return true;
  var code = ex.data && ex.data.code;
  return code === 'email_taken' || code === 'username_and_email_taken' || code === 'email_already_bound_self' || code === 'email_blacklisted';
}
function shouldStartOtpCooldown(ex){
  return !!(ex && ex.status === 429 && ex.retryAfter > 0 && !isNoCooldownOtpError(ex));
}
function clearCountdown(btn, idleText, storageKey, email){
  if (!btn) return;
  if (btn._cdTimer) { clearInterval(btn._cdTimer); btn._cdTimer = 0; }
  if (storageKey) {
    try { sessionStorage.removeItem(otpStorageKey(storageKey, email)); } catch (e) {}
  }
  btn.disabled = false;
  btn.textContent = idleText || '发送验证码';
}
function runCountdownUntil(btn, endAt, idleText, storageKey, email){
  if (btn._cdTimer) { clearInterval(btn._cdTimer); btn._cdTimer = 0; }
  function clearKey(){
    if (!storageKey) return;
    try { sessionStorage.removeItem(otpStorageKey(storageKey, email)); } catch (e) {}
  }
  var last = -1;
  function tick(){
    var left = Math.ceil((endAt - Date.now()) / 1000);
    if (left <= 0) {
      if (btn._cdTimer) { clearInterval(btn._cdTimer); btn._cdTimer = 0; }
      clearKey();
      btn.disabled = false;
      btn.textContent = idleText;
      return false;
    }
    btn.disabled = true;
    if (left !== last) {
      last = left;
      btn.textContent = left + 's 后重发';
    }
    return true;
  }
  if (tick()) {
    btn._cdTimer = setInterval(tick, 250);
  }
}
function startCountdown(btn, seconds, idleText, storageKey, email){
  var sec = Math.max(1, Number(seconds) || 60);
  var endAt = Date.now() + sec * 1000;
  if (storageKey) {
    try { sessionStorage.setItem(otpStorageKey(storageKey, email), String(endAt)); } catch (e) {}
  }
  runCountdownUntil(btn, endAt, idleText, storageKey, email);
}
function restoreCountdown(btn, idleText, storageKey, email){
  if (btn._cdTimer) { clearInterval(btn._cdTimer); btn._cdTimer = 0; }
  if (!storageKey) {
    btn.disabled = false;
    btn.textContent = idleText || '发送验证码';
    return false;
  }
  var key = otpStorageKey(storageKey, email);
  var endAt = 0;
  try { endAt = Number(sessionStorage.getItem(key) || '0'); } catch (e) {}
  if (endAt > Date.now()) {
    runCountdownUntil(btn, endAt, idleText, storageKey, email);
    return true;
  }
  if (endAt) {
    try { sessionStorage.removeItem(key); } catch (e) {}
  }
  btn.disabled = false;
  btn.textContent = idleText || '发送验证码';
  return false;
}
window.addEventListener('pageshow', function(e){
  if (e.persisted) location.reload();
});
function currentThemeName(){
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}
function mountHumanSlider(container, opts){
  opts = opts || {};
  var purpose = opts.purpose || 'login';
  var onVerified = opts.onVerified || function(){};
  var onReset = opts.onReset || function(){};
  var challenge = null;
  var humanToken = '';
  var dragging = false;
  var verifying = false;
  var startX = 0;
  var startAt = 0;
  var ratio = 0;
  var trail = [];
  var maxTravel = 1;

  container.innerHTML =
    '<div class="hv-box">' +
      '<div class="hv-head">' +
        '<span class="hv-title">人机验证</span>' +
        '<div class="hv-head-right">' +
          '<span class="hv-badge">待验证</span>' +
          '<button class="hv-refresh" type="button" aria-label="刷新人机验证" title="刷新">↻</button>' +
        '</div>' +
      '</div>' +
      '<div class="hv-track">' +
        '<div class="hv-fill"></div>' +
        '<div class="hv-target" aria-hidden="true"></div>' +
        '<div class="hv-label">拖动滑块至高亮缺口</div>' +
        '<div class="hv-thumb" role="slider" tabindex="0" aria-label="人机验证滑块" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">→</div>' +
      '</div>' +
      '<div class="hv-msg" role="status"></div>' +
    '</div>';

  var box = container.querySelector('.hv-box');
  var badge = container.querySelector('.hv-badge');
  var refreshBtn = container.querySelector('.hv-refresh');
  var track = container.querySelector('.hv-track');
  var fill = container.querySelector('.hv-fill');
  var targetEl = container.querySelector('.hv-target');
  var labelEl = container.querySelector('.hv-label');
  var thumb = container.querySelector('.hv-thumb');
  var msgEl = container.querySelector('.hv-msg');

  function setMsg(text, kind){
    msgEl.textContent = text || '';
    msgEl.className = 'hv-msg' + (kind ? (' is-' + kind) : '');
  }
  function measureTravel(){
    var tw = track.clientWidth || 300;
    var bw = thumb.offsetWidth || 42;
    maxTravel = Math.max(80, tw - bw - 4);
  }
  function applyVisual(r){
    measureTravel();
    var clamped = Math.max(0, Math.min(1, r));
    ratio = clamped;
    var px = Math.round(clamped * maxTravel);
    thumb.style.transform = 'translateX(' + px + 'px)';
    fill.style.width = (px + (thumb.offsetWidth || 42) + 2) + 'px';
    thumb.setAttribute('aria-valuenow', String(Math.round(clamped * 100)));
  }
  function applyTarget(ch){
    challenge = ch || null;
    if (!ch || typeof ch.target_ratio !== 'number') return;
    measureTravel();
    var px = Math.round(Math.max(0, Math.min(1, ch.target_ratio)) * maxTravel);
    targetEl.style.left = (px + 1) + 'px';
  }
  function setVerified(tok){
    humanToken = tok || '';
    box.classList.remove('is-err', 'hv-shake');
    box.classList.add('is-ok');
    badge.textContent = '已通过';
    labelEl.textContent = '人机验证已通过';
    thumb.textContent = '✓';
    setMsg('', '');
    onVerified(humanToken);
  }
  function clearVerified(){
    humanToken = '';
    box.classList.remove('is-ok', 'is-err');
    badge.textContent = '待验证';
    labelEl.textContent = '拖动滑块至高亮缺口';
    thumb.textContent = '→';
    applyVisual(0);
    onReset();
  }
  async function loadChallenge(nextCh){
    verifying = false;
    dragging = false;
    clearVerified();
    setMsg('', '');
    if (nextCh && nextCh.hv_token) {
      applyTarget(nextCh);
      return nextCh;
    }
    try {
      var res = await api('/api/auth/human-verify/challenge?purpose=' + encodeURIComponent(purpose), {
        credentials: 'include',
        cache: 'no-store'
      });
      applyTarget(res);
      return res;
    } catch (ex) {
      setMsg((ex && ex.message) || '验证加载失败，请点击刷新重试', 'err');
      return null;
    }
  }
  async function submitDrag(finalRatio, durMs, dragTrail){
    if (!challenge || !challenge.hv_token) {
      await loadChallenge();
      return;
    }
    verifying = true;
    badge.textContent = '验证中';
    try {
      var res = await api('/api/auth/human-verify/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          hv_token: challenge.hv_token,
          purpose: purpose,
          position: Number(finalRatio.toFixed(4)),
          duration_ms: Math.max(1, Math.round(durMs)),
          trail: dragTrail
        }),
        credentials: 'include',
        cache: 'no-store'
      });
      verifying = false;
      setVerified(res.human_token || '');
    } catch (ex) {
      verifying = false;
      box.classList.add('is-err', 'hv-shake');
      setTimeout(function(){ box.classList.remove('hv-shake'); }, 300);
      setMsg((ex && ex.message) || '验证未通过，请重新拖动', 'err');
      var nextCh = ex && ex.data && ex.data.next_challenge;
      badge.textContent = '待验证';
      applyVisual(0);
      if (nextCh && nextCh.hv_token) {
        applyTarget(nextCh);
      } else {
        loadChallenge();
      }
      onReset();
    }
  }

  thumb.addEventListener('pointerdown', function(e){
    if (humanToken || verifying) return;
    if (!challenge || !challenge.hv_token) { loadChallenge(); return; }
    dragging = true;
    box.classList.remove('is-err');
    setMsg('', '');
    measureTravel();
    startX = e.clientX;
    startAt = Date.now();
    trail = [[0, 0]];
    try { thumb.setPointerCapture(e.pointerId); } catch (e2) {}
  });
  thumb.addEventListener('pointermove', function(e){
    if (!dragging) return;
    var r = Math.max(0, Math.min(1, (e.clientX - startX) / maxTravel));
    applyVisual(r);
    var elapsed = Math.max(0, Date.now() - startAt);
    if (trail.length < 180) {
      var last = trail[trail.length - 1];
      if (!last || Math.abs(r - last[1]) >= 0.008 || elapsed - last[0] >= 25) {
        trail.push([elapsed, Number(r.toFixed(4))]);
      }
    }
  });
  function endDrag(){
    if (!dragging) return;
    dragging = false;
    var elapsed = Math.max(0, Date.now() - startAt);
    trail.push([elapsed, Number(ratio.toFixed(4))]);
    if (ratio < 0.06) {
      applyVisual(0);
      return;
    }
    submitDrag(ratio, elapsed, trail);
  }
  thumb.addEventListener('pointerup', endDrag);
  thumb.addEventListener('pointercancel', endDrag);
  thumb.addEventListener('keydown', function(e){
    if (humanToken || verifying) return;
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      if (!startAt) { startAt = Date.now() - 260; trail = [[0, 0], [80, 0.2], [160, 0.45]]; }
      var nr = Math.min(1, ratio + 0.05);
      applyVisual(nr);
      trail.push([Math.max(1, Date.now() - startAt), Number(nr.toFixed(4))]);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      var nl = Math.max(0, ratio - 0.05);
      applyVisual(nl);
      if (startAt) trail.push([Math.max(1, Date.now() - startAt), Number(nl.toFixed(4))]);
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      if (ratio >= 0.1) {
        var dur = startAt ? Math.max(220, Date.now() - startAt) : 420;
        var tList = trail.length >= 4 ? trail : [[0, 0], [100, Number((ratio * 0.35).toFixed(4))], [220, Number((ratio * 0.72).toFixed(4))], [dur, Number(ratio.toFixed(4))]];
        submitDrag(ratio, dur, tList);
        startAt = 0;
        trail = [];
      }
    }
  });
  refreshBtn.addEventListener('click', function(){
    loadChallenge();
  });
  window.addEventListener('resize', function(){
    if (challenge) applyTarget(challenge);
    applyVisual(ratio);
  });

  loadChallenge(opts.initialChallenge || null);
  return {
    reset: function(nextCh){ return loadChallenge(nextCh || null); },
    getToken: function(){ return humanToken; }
  };
}
function isCaptchaError(ex){
  var d = ex && ex.data;
  return !!(d && (d.code === 'captcha_invalid' || d.code === 'captcha_required' || d.field === 'captcha'));
}
function openHumanVerifyModal(opts){
  opts = opts || {};
  var bg = $('hvModal');
  if (!bg) return Promise.resolve(null);
  var desc = $('hvModalDesc');
  var slot = $('hvModalSlider');
  var cancelBtn = $('hvModalCancel');
  if (desc) {
    desc.textContent = opts.summary || '检测到当前网络或操作存在风险，请先完成人机验证。';
  }
  bg.hidden = false;
  return new Promise(function(resolve){
    var settled = false;
    function finish(val){
      if (settled) return;
      settled = true;
      bg.hidden = true;
      cancelBtn.removeEventListener('click', onCancel);
      resolve(val);
    }
    function onCancel(){ finish(null); }
    cancelBtn.addEventListener('click', onCancel);
    mountHumanSlider(slot, {
      purpose: opts.purpose || 'login',
      initialChallenge: opts.initialChallenge || null,
      onVerified: function(tok){
        setTimeout(function(){ finish({ humanToken: tok, turnstileToken: '' }); }, reduce ? 0 : 280);
      }
    });
  });
}
"""

# Shared by login/signup: system announcement shown before login.
ANNOUNCEMENT_JS = r"""
// System announcement: public, shown before login as well as in the app.
(function(){
  var HIDDEN_KEY = 'opencelst_announcement_hidden_today_v1';
  var DISMISSED_KEY = 'opencelst_announcement_dismissed_v1';
  function dayKey(){ var d = new Date(); function p(n){ return (n < 10 ? '0' : '') + n; } return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()); }
  function readMap(store, key){ try { var v = JSON.parse(store.getItem(key) || '{}'); return (v && typeof v === 'object') ? v : {}; } catch (e) { return {}; } }
  function writeMap(store, key, map){ try { store.setItem(key, JSON.stringify(map)); } catch (e) {} }
  api('/api/announcement', { cache:'no-store', timeout:8000 }).then(function(j){
    var ann = j && j.announcement;
    if (!ann || ann.enabled === false) return;
    var title = String(ann.title || '').trim();
    var content = String(ann.content || '').trim();
    if (!title && !content) return;
    var ack = String(ann.ack_key || ann.id || '').trim();
    if (!ack) return;
    var now = Date.now();
    if (ann.starts_at && now < Date.parse(ann.starts_at)) return;
    if (ann.ends_at && now > Date.parse(ann.ends_at)) return;
    var today = dayKey();
    if (readMap(localStorage, HIDDEN_KEY)[ack] === today) return;
    if (readMap(sessionStorage, DISMISSED_KEY)[ack] === today) return;
    var tries = 0;
    (function show(){
      if (document.querySelector('.oc-alert-bg:not([hidden])')) {
        if (++tries < 20) setTimeout(show, 800);
        return;
      }
      var bg = document.createElement('div');
      bg.className = 'oc-alert-bg';
      bg.id = 'annModal';
      bg.setAttribute('role', 'dialog');
      bg.setAttribute('aria-modal', 'true');
      bg.setAttribute('aria-labelledby', 'annTitle');
      var box = document.createElement('div');
      box.className = 'oc-alert';
      var body = document.createElement('div');
      body.className = 'oc-alert-body';
      var h = document.createElement('h3');
      h.id = 'annTitle';
      h.textContent = title || '系统公告';
      body.appendChild(h);
      if (content) {
        var p = document.createElement('p');
        p.style.whiteSpace = 'pre-line';
        p.textContent = content;
        body.appendChild(p);
      }
      var acts = document.createElement('div');
      acts.className = 'oc-alert-acts';
      function close(hideToday){
        if (hideToday) {
          var map = readMap(localStorage, HIDDEN_KEY);
          Object.keys(map).forEach(function(k){ if (map[k] !== today) delete map[k]; });
          map[ack] = today;
          writeMap(localStorage, HIDDEN_KEY, map);
        } else {
          var smap = readMap(sessionStorage, DISMISSED_KEY);
          smap[ack] = today;
          writeMap(sessionStorage, DISMISSED_KEY, smap);
        }
        bg.remove();
      }
      var hideBtn = document.createElement('button');
      hideBtn.type = 'button';
      hideBtn.className = 'oc-alert-btn';
      hideBtn.textContent = '今日不再显示';
      hideBtn.addEventListener('click', function(){ close(true); });
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'oc-alert-btn cancel';
      okBtn.textContent = '我知道了';
      okBtn.addEventListener('click', function(){ close(false); });
      acts.appendChild(hideBtn);
      acts.appendChild(okBtn);
      box.appendChild(body);
      box.appendChild(acts);
      bg.appendChild(box);
      document.body.appendChild(bg);
      okBtn.focus();
    })();
  }).catch(function(){});
})();
"""

LOGIN_BODY = r"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">Account</span>
      <h1><span class="grad">登录 OpenCELST</span></h1>
      <p class="lead">使用用户名、8 位用户 ID 或已绑定邮箱登录。</p>
    </section>

    <div class="auth-wrap">
      <aside class="client-banner" id="clientAppBanner" role="region" aria-label="客户端下载推荐" hidden>
        <div class="client-banner-ico" aria-hidden="true">OC</div>
        <div class="client-banner-copy">
          <p class="client-banner-title">推荐使用 OpenCELST 客户端</p>
          <p class="client-banner-sub">原生录音评测、离线题包与通知体验更稳定</p>
        </div>
        <div class="client-banner-actions">
          <a class="client-banner-dl" id="clientBannerDownload" href="https://opencelst.cv/download" target="_blank" rel="noopener noreferrer">Download</a>
          <button class="client-banner-close" type="button" id="dismissClientBanner" aria-label="关闭横幅">×</button>
        </div>
      </aside>
      <section class="auth-card">
        <div class="auth-active" id="activeBox" hidden>
          <div class="auth-avatar" id="activeAvatar"></div>
          <div>
            <h2 id="activeName"></h2>
            <p class="auth-uid" id="activeUid"></p>
          </div>
          <p class="auth-sub" style="margin-bottom:0">当前浏览器仅支持单个账号同时在线。如需切换账号，请先退出登录。</p>
          <div class="auth-active-btns">
            <a class="btn btn-primary" id="continueBtn" href="https://app.opencelst.cv/">进入在线测评</a>
            <button class="btn btn-ghost" type="button" id="logoutBtn">退出当前账号</button>
          </div>
        </div>

        <div class="auth-checking" id="loginChecking" role="status" aria-live="polite">
          <div class="auth-spin" id="loginCheckSpin" aria-hidden="true"></div>
          <p class="auth-sub" id="loginCheckMsg" style="margin:0">正在进行安全风险评估…</p>
          <button class="btn btn-ghost" type="button" id="loginCheckRetry" hidden>重新检测</button>
        </div>

        <div class="auth-hv-gate" id="loginHvGate" hidden>
          <h2>安全人机验证</h2>
          <p class="auth-sub" id="loginHvGateDesc" style="margin:0">请先完成人机验证后再进入登录页面。</p>
          <div id="loginHvInline"></div>
        </div>

        <form class="auth-form" id="loginForm" novalidate hidden>
          <h2>欢迎回来</h2>
          <p class="auth-sub">登录后可进入在线测评、同步成绩并提交问题反馈。</p>
          <div class="auth-seg" role="tablist" aria-label="登录方式" style="display:flex;gap:6px;padding:4px;border-radius:999px;background:var(--fill,rgba(120,120,128,.16));margin-bottom:14px;">
            <button type="button" class="auth-seg-btn is-active" id="modePwBtn" style="flex:1;border:0;border-radius:999px;padding:8px 10px;font-size:13px;font-weight:600;cursor:pointer;background:var(--bg2,#fff);color:var(--fg,#000);transition:all .18s;">密码登录</button>
            <button type="button" class="auth-seg-btn" id="modeEmailBtn" style="flex:1;border:0;border-radius:999px;padding:8px 10px;font-size:13px;font-weight:600;cursor:pointer;background:transparent;color:var(--dim,#666);transition:all .18s;">邮箱验证码</button>
          </div>
          <div id="pwLoginFields">
            <div class="auth-field">
              <label for="ident">用户名 / 8 位用户 ID / 邮箱</label>
              <input class="auth-input" type="text" id="ident" autocomplete="username" maxlength="120" required>
            </div>
            <div class="auth-field">
              <label for="pw">密码</label>
              <input class="auth-input" type="password" id="pw" autocomplete="current-password" maxlength="72" required>
            </div>
          </div>
          <div id="emailLoginFields" hidden>
            <div class="auth-field">
              <label for="loginEmail">已绑定邮箱</label>
              <input class="auth-input" type="email" id="loginEmail" autocomplete="email" maxlength="120">
            </div>
            <div class="auth-field">
              <label for="loginEmailCode">6 位验证码</label>
              <div class="auth-row">
                <input class="auth-input" type="text" id="loginEmailCode" inputmode="numeric" maxlength="6" placeholder="000000">
                <button class="auth-code-btn" type="button" id="loginEmailSend">发送验证码</button>
              </div>
            </div>
          </div>
          <div class="auth-field">
            <label for="loginCaptchaCode">图形验证码</label>
            <div class="auth-captcha-row">
              <input class="auth-input" type="text" id="loginCaptchaCode" maxlength="4" autocomplete="off" spellcheck="false" autocapitalize="characters" placeholder="4 位字符" required>
              <div class="auth-captcha-box" id="loginCaptchaBtn" role="img" aria-label="图形验证码">
                <img id="loginCaptchaImg" alt="4 位图形验证码">
              </div>
            </div>
          </div>
          <div class="auth-err" id="err" role="alert"></div>
          <button class="btn btn-primary auth-submit" type="submit" id="submitBtn">登录</button>
          <div class="auth-links">
            <button class="auth-link-btn" type="button" id="toReset">忘记密码？</button>
            <a id="toSignup" href="https://app.opencelst.cv/signup">注册新账号</a>
          </div>
        </form>

        <form class="auth-form auth-reset" id="resetForm" novalidate hidden>
          <h2>重置密码</h2>
          <p class="auth-sub">仅限已绑定邮箱的账号通过 6 位验证码重置密码；重置后，所有设备（含网页端）的旧登录态将自动退出。</p>
          <div class="auth-field">
            <label for="rsEmail">已绑定邮箱</label>
            <input class="auth-input" type="email" id="rsEmail" autocomplete="email" maxlength="120" required>
          </div>
          <div class="auth-field">
            <label for="rsCode">6 位验证码</label>
            <div class="auth-row">
              <input class="auth-input" type="text" id="rsCode" inputmode="numeric" maxlength="6" placeholder="000000" required>
              <button class="auth-code-btn" type="button" id="rsSend">发送验证码</button>
            </div>
          </div>
          <div class="auth-field">
            <label for="rsPw">新密码<small>6–72 位</small></label>
            <input class="auth-input" type="password" id="rsPw" autocomplete="new-password" maxlength="72" required>
          </div>
          <div class="auth-field">
            <label for="rsCaptchaCode">图形验证码</label>
            <div class="auth-captcha-row">
              <input class="auth-input" type="text" id="rsCaptchaCode" maxlength="4" autocomplete="off" spellcheck="false" autocapitalize="characters" placeholder="4 位字符" required>
              <div class="auth-captcha-box" id="rsCaptchaBtn" role="img" aria-label="图形验证码">
                <img id="rsCaptchaImg" alt="4 位图形验证码">
              </div>
            </div>
          </div>
          <div class="auth-err" id="rsErr" role="alert"></div>
          <button class="btn btn-primary auth-submit" type="submit" id="rsSubmit">确认重置密码</button>
          <div class="auth-links">
            <button class="auth-link-btn" type="button" id="backLogin">返回登录</button>
          </div>
        </form>
      </section>
    </div>
  </div>
  <div class="oc-alert-bg" id="hvModal" role="dialog" aria-modal="true" aria-labelledby="hvModalTitle" aria-describedby="hvModalDesc" hidden>
    <div class="oc-hv-modal">
      <div class="oc-hv-body">
        <h3 id="hvModalTitle">安全人机验证</h3>
        <p id="hvModalDesc">检测到当前网络或操作存在风险，请先完成人机验证。</p>
        <div id="hvModalSlider"></div>
      </div>
      <div class="oc-hv-acts">
        <button class="oc-hv-cancel" type="button" id="hvModalCancel">取消</button>
      </div>
    </div>
  </div>
</main>"""

LOGIN_JS = AUTH_JS_HELPERS + r"""
$('toSignup').href = withNext('https://app.opencelst.cv/signup');
$('continueBtn').href = NEXT_URL;
var pendingHumanProof = null;
var checkingRisk = false;
var loginCaptchaToken = '';
var rsCaptchaToken = '';
if (Q.get('deleted') === '1') {
  toast('<span class="ck">✓</span><span>账号已永久注销，感谢曾使用 OpenCELST</span>');
  try { history.replaceState(null, '', location.pathname); } catch (e) {}
} else if (Q.get('reason')) {
  var reasonCode = Q.get('reason');
  if (reasonCode === 'password_reset') {
    toast('<span>账号密码已重置，当前设备的旧登录态已自动失效，请使用新密码重新登录</span>');
  } else if (reasonCode === 'password_change') {
    toast('<span>账号密码已在其他设备修改，当前设备的旧登录态已自动失效，请使用新密码重新登录</span>');
  } else if (reasonCode === 'account_banned') {
    toast('<span>账号已被封禁，所有设备已退出登录。如有异议请发送邮件至 support@opencelst.cv 并附用户 ID 申请人工审核</span>');
  } else if (reasonCode === 'session_expired') {
    toast('<span>登录态已失效，请重新登录</span>');
  }
  try {
    var cleanParams = new URLSearchParams(location.search);
    cleanParams.delete('reason');
    var qs = cleanParams.toString();
    history.replaceState(null, '', location.pathname + (qs ? ('?' + qs) : ''));
  } catch (e) {}
}

function loadGraphicCaptcha(btnId, imgId, onToken){
  var btn = $(btnId);
  var img = $(imgId);
  if (!btn || !img) return Promise.resolve(null);
  btn.classList.add('is-loading');
  return api('/api/auth/captcha?theme=' + encodeURIComponent(currentThemeName()), {
    credentials: 'include',
    cache: 'no-store'
  }).then(function(c){
    onToken(c.captcha_token || '');
    if (c.image_data_url) img.src = c.image_data_url;
    else if (c.image_b64) img.src = 'data:image/png;base64,' + c.image_b64;
    btn.classList.remove('is-loading');
    return c;
  }).catch(function(){
    btn.classList.remove('is-loading');
    return null;
  });
}
function refreshLoginCaptcha(clearInput){
  if (clearInput) $('loginCaptchaCode').value = '';
  return loadGraphicCaptcha('loginCaptchaBtn', 'loginCaptchaImg', function(t){ loginCaptchaToken = t; });
}
function refreshResetCaptcha(clearInput){
  if (clearInput) $('rsCaptchaCode').value = '';
  return loadGraphicCaptcha('rsCaptchaBtn', 'rsCaptchaImg', function(t){ rsCaptchaToken = t; });
}
var loginHvSlider = null;
(function setupBackGuardForLogin(){
  try {
    if (history.length <= 1) {
      var prevDest = (document.referrer && !/\/login(\/|$|\?)/i.test(document.referrer)) ? document.referrer : 'https://opencelst.cv/';
      history.replaceState({ ocLoginGuard: 'root' }, '', location.href);
      history.pushState({ ocLoginGuard: 'page' }, '', location.href);
      window.addEventListener('popstate', function(ev){
        if (ev.state && ev.state.ocLoginGuard === 'root') {
          location.replace(prevDest);
        }
      });
    }
  } catch (e) {}
})();

function showChecking(msg, showRetry){
  $('activeBox').hidden = true;
  $('loginHvGate').hidden = true;
  $('loginForm').hidden = true;
  $('resetForm').hidden = true;
  $('loginChecking').hidden = false;
  $('loginCheckSpin').hidden = !!showRetry;
  $('loginCheckRetry').hidden = !showRetry;
  $('loginCheckMsg').textContent = msg || '正在进行安全风险评估…';
}

function revealLoginForm(){
  $('loginChecking').hidden = true;
  $('activeBox').hidden = true;
  $('loginHvGate').hidden = true;
  $('resetForm').hidden = true;
  $('loginForm').hidden = false;
  syncClientBanner(false);
  if (!loginCaptchaToken) refreshLoginCaptcha(false);
}

function showHvGate(summary, initialChallenge){
  $('loginChecking').hidden = true;
  $('activeBox').hidden = true;
  $('loginForm').hidden = true;
  $('resetForm').hidden = true;
  $('loginHvGate').hidden = false;
  $('loginHvGateDesc').textContent = summary || '检测到异常行为或风险网络，请先完成人机验证后再进入登录页面。';
  if (!loginHvSlider) {
    loginHvSlider = mountHumanSlider($('loginHvInline'), {
      purpose: 'login',
      initialChallenge: initialChallenge || null,
      onVerified: function(tok){
        pendingHumanProof = { humanToken: tok };
        revealLoginForm();
      },
      onReset: function(){ pendingHumanProof = null; }
    });
  } else {
    loginHvSlider.reset(initialChallenge || null);
  }
}

$('loginCheckRetry').addEventListener('click', function(){
  checkLoginRiskStatus(false);
});

async function checkLoginRiskStatus(forcePrompt){
  if (checkingRisk) return;
  checkingRisk = true;
  showChecking('正在进行安全风险评估…', false);
  try {
    var st = await api('/api/auth/risk-status?scene=login', { credentials:'include', cache:'no-store' });
    if (st && st.require_human_verify && (forcePrompt || !pendingHumanProof)) {
      showHvGate(
        st.risk_summary || '检测到异常行为或风险网络，请先完成人机验证后再进入登录页面。',
        st.human_challenge || null
      );
    } else if (st && st.ok) {
      revealLoginForm();
    } else {
      showChecking('安全环境检测失败，请检查网络后重试。', true);
    }
  } catch (e) {
    showChecking('安全环境检测失败，请检查网络后重试。', true);
  } finally {
    checkingRisk = false;
  }
}

function showActive(user){
  $('loginChecking').hidden = true;
  $('loginHvGate').hidden = true;
  $('loginForm').hidden = true;
  $('resetForm').hidden = true;
  $('activeBox').hidden = false;
  syncClientBanner(true);
  $('activeName').textContent = user.username;
  $('activeUid').textContent = 'ID: ' + user.user_id + (user.email ? (' · ' + user.email) : ' · 未绑定邮箱');
  renderAvatarNode($('activeAvatar'), user);
}
function showLogin(){
  revealLoginForm();
}

$('toReset').addEventListener('click', function(){
  $('loginForm').hidden = true;
  $('resetForm').hidden = false;
  $('rsErr').textContent = '';
  if (!rsCaptchaToken) refreshResetCaptcha(false);
});
$('backLogin').addEventListener('click', function(){
  $('resetForm').hidden = true;
  $('loginForm').hidden = false;
  $('err').textContent = '';
  if (!loginCaptchaToken) refreshLoginCaptcha(false);
});

$('logoutBtn').addEventListener('click', async function(){
  var btn = $('logoutBtn'); btn.disabled = true; btn.textContent = '正在退出…';
  var logoutRes = null;
  try {
    logoutRes = await api('/api/auth/logout', { method:'POST', credentials:'include', cache:'no-store' });
  } catch (e) {}
  broadcastAuth('logout', '');
  btn.disabled = false; btn.textContent = '退出当前账号';
  pendingHumanProof = null;
  loginCaptchaToken = '';
  $('loginCaptchaCode').value = '';
  toast('<span class="ck">✓</span><span>已退出登录</span>');
  if (logoutRes && logoutRes.require_human_verify) {
    showHvGate(
      logoutRes.risk_summary || '检测到短时间内多次退出登录，请先完成人机验证后再进入登录页面。',
      logoutRes.human_challenge || null
    );
  } else {
    checkLoginRiskStatus(false);
  }
});

var loginMode = 'password';
function setLoginMode(mode){
  loginMode = mode === 'email' ? 'email' : 'password';
  var isEmail = loginMode === 'email';
  $('pwLoginFields').hidden = isEmail;
  $('emailLoginFields').hidden = !isEmail;
  $('modePwBtn').style.background = isEmail ? 'transparent' : 'var(--bg2,#fff)';
  $('modePwBtn').style.color = isEmail ? 'var(--dim,#666)' : 'var(--fg,#000)';
  $('modeEmailBtn').style.background = isEmail ? 'var(--bg2,#fff)' : 'transparent';
  $('modeEmailBtn').style.color = isEmail ? 'var(--fg,#000)' : 'var(--dim,#666)';
  $('err').textContent = '';
}
$('modePwBtn').addEventListener('click', function(){ setLoginMode('password'); });
$('modeEmailBtn').addEventListener('click', function(){ setLoginMode('email'); });

var loginEmailCooldown = 0, loginEmailTimer = null;
$('loginEmailSend').addEventListener('click', async function(){
  $('err').textContent = '';
  var email = $('loginEmail').value.trim();
  if (!email) { $('err').textContent = '请输入已绑定邮箱'; $('loginEmail').focus(); return; }
  var btn = $('loginEmailSend'); btn.disabled = true; btn.textContent = '发送中…';
  try {
    var res = await api('/api/auth/email/send-code', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: email, purpose: 'email_login' }),
      credentials: 'include'
    });
    toast('<span class="ck">✓</span><span>登录验证码已发送</span>');
    startCountdown(btn, (res && res.resend_cooldown) || 60, '重新发送', 'email_login', email);
  } catch (ex) {
    if (shouldStartOtpCooldown(ex)) {
      startCountdown(btn, ex.retryAfter, '重新发送', 'email_login', email);
    } else {
      btn.disabled = false; btn.textContent = '发送验证码';
    }
    $('err').textContent = ex.message || '验证码发送失败';
  }
});
$('loginEmail').addEventListener('input', function(){
  restoreCountdown($('loginEmailSend'), '发送验证码', 'email_login', $('loginEmail').value.trim());
});

async function submitLoginRequest(ident, pw, captchaToken, captchaCode, proof){
  var body = {
    identifier: ident,
    password: pw,
    captcha_token: captchaToken,
    captcha_code: captchaCode
  };
  if (proof && proof.humanToken) body.human_token = proof.humanToken;
  if (proof && proof.turnstileToken) body.turnstile = proof.turnstileToken;
  return api('/api/auth/login', {
    method:'POST',
    headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify(body),
    credentials:'include',
    cache:'no-store'
  });
}

async function submitEmailLoginRequest(email, code, captchaToken, captchaCode, proof){
  var body = {
    email: email,
    code: code,
    captcha_token: captchaToken,
    captcha_code: captchaCode
  };
  if (proof && proof.humanToken) body.human_token = proof.humanToken;
  if (proof && proof.turnstileToken) body.turnstile = proof.turnstileToken;
  return api('/api/auth/login-email-code', {
    method:'POST',
    headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify(body),
    credentials:'include',
    cache:'no-store'
  });
}

$('loginForm').addEventListener('submit', async function(e){
  e.preventDefault();
  $('err').textContent = '';
  var isEmail = loginMode === 'email';
  var ident = isEmail ? $('loginEmail').value.trim() : $('ident').value.trim();
  var pw = isEmail ? $('loginEmailCode').value.trim() : $('pw').value;
  var capCode = $('loginCaptchaCode').value.trim().toUpperCase();
  if (isEmail) {
    if (!ident || !/^\d{6}$/.test(pw)) { $('err').textContent = '请输入已绑定邮箱与 6 位验证码'; return; }
  } else {
    if (!ident || !pw) { $('err').textContent = '请输入用户名/ID/邮箱和密码'; return; }
  }
  if (!/^[A-Za-z0-9]{4}$/.test(capCode)) { $('err').textContent = '请输入 4 位图形数字字母验证码'; $('loginCaptchaCode').focus(); return; }
  var btn = $('submitBtn'); btn.disabled = true; btn.textContent = '登录中…';
  var usedProof = pendingHumanProof;
  pendingHumanProof = null;
  var doSubmit = function(proof){
    return isEmail
      ? submitEmailLoginRequest(ident, pw, loginCaptchaToken, capCode, proof)
      : submitLoginRequest(ident, pw, loginCaptchaToken, capCode, proof);
  };
  try {
    var j = await doSubmit(usedProof);
    broadcastAuth('login', j.user && j.user.user_id);
    location.replace(NEXT_URL);
  } catch (ex) {
    if (ex && ex.data && ex.data.code === 'human_verification_required') {
      btn.textContent = '等待验证…';
      var nextProof = await openHumanVerifyModal({
        purpose: 'login',
        summary: ex.data.risk_summary || ex.message || '请先完成人机验证。',
        initialChallenge: ex.data.human_challenge || null
      });
      if (nextProof && nextProof.humanToken) {
        btn.textContent = '登录中…';
        try {
          var j2 = await doSubmit(nextProof);
          broadcastAuth('login', j2.user && j2.user.user_id);
          location.replace(NEXT_URL);
          return;
        } catch (ex2) {
          $('err').textContent = ex2.message || '登录失败，请重试';
          if (isCaptchaError(ex2)) refreshLoginCaptcha(true);
        }
      } else {
        $('err').textContent = '已取消人机验证';
      }
    } else {
      $('err').textContent = ex.message || '登录失败，请重试';
      if (isCaptchaError(ex)) refreshLoginCaptcha(true);
    }
    btn.disabled = false; btn.textContent = '登录';
  }
});

restoreCountdown($('rsSend'), '发送验证码', 'reset_password', $('rsEmail').value.trim());
$('rsEmail').addEventListener('input', function(){
  restoreCountdown($('rsSend'), '发送验证码', 'reset_password', $('rsEmail').value.trim());
});

async function sendResetOtp(email, proof){
  var body = { email: email, purpose:'reset_password', client_platform:'web' };
  if (proof && proof.humanToken) body.human_token = proof.humanToken;
  if (proof && proof.turnstileToken) body.turnstile = proof.turnstileToken;
  return api('/api/auth/email/send-code', {
    method:'POST',
    headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify(body),
    credentials:'include',
    cache:'no-store'
  });
}

$('rsSend').addEventListener('click', async function(){
  var btn = $('rsSend');
  if (btn.disabled) return;
  $('rsErr').textContent = '';
  var email = $('rsEmail').value.trim();
  if (!email) { $('rsErr').textContent = '请先输入已绑定邮箱'; return; }
  var prevText = btn.textContent || '发送验证码';
  btn.disabled = true; btn.textContent = '发送中…';
  try {
    var res = await sendResetOtp(email, null);
    var cd = (res && res.resend_cooldown) || 60;
    startCountdown(btn, cd, '重新发送', 'reset_password', email);
    toast('<span class="ck">✓</span><span>验证码已发送，30 分钟内有效</span>');
  } catch (ex) {
    if (ex && ex.data && ex.data.code === 'human_verification_required') {
      var proof = await openHumanVerifyModal({
        purpose: 'send_code',
        summary: ex.data.risk_summary || ex.message || '请先完成人机验证。',
        initialChallenge: ex.data.human_challenge || null
      });
      if (proof && proof.humanToken) {
        try {
          var res2 = await sendResetOtp(email, proof);
          var cd2 = (res2 && res2.resend_cooldown) || 60;
          startCountdown(btn, cd2, '重新发送', 'reset_password', email);
          toast('<span class="ck">✓</span><span>验证码已发送，30 分钟内有效</span>');
          return;
        } catch (ex2) {
          $('rsErr').textContent = ex2.message || '发送失败';
          if (shouldStartOtpCooldown(ex2)) { startCountdown(btn, ex2.retryAfter, '重新发送', 'reset_password', email); return; }
        }
      } else {
        $('rsErr').textContent = '已取消人机验证';
      }
      btn.disabled = false; btn.textContent = prevText;
      return;
    }
    $('rsErr').textContent = ex.message || '发送失败';
    if (shouldStartOtpCooldown(ex)) {
      startCountdown(btn, ex.retryAfter, '重新发送', 'reset_password', email);
    } else {
      btn.disabled = false; btn.textContent = prevText;
    }
  }
});

async function submitResetPw(email, code, pw, captchaToken, captchaCode, proof){
  var body = {
    email: email,
    code: code,
    new_password: pw,
    captcha_token: captchaToken,
    captcha_code: captchaCode
  };
  if (proof && proof.humanToken) body.human_token = proof.humanToken;
  if (proof && proof.turnstileToken) body.turnstile = proof.turnstileToken;
  return api('/api/auth/password-reset', {
    method:'POST',
    headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify(body),
    credentials:'include',
    cache:'no-store'
  });
}

$('resetForm').addEventListener('submit', async function(e){
  e.preventDefault();
  $('rsErr').textContent = '';
  var email = $('rsEmail').value.trim();
  var code = $('rsCode').value.trim();
  var pw = $('rsPw').value;
  var capCode = $('rsCaptchaCode').value.trim().toUpperCase();
  if (!email || !/^\d{6}$/.test(code) || pw.length < 6) {
    $('rsErr').textContent = '请填写邮箱、6 位验证码和至少 6 位新密码'; return;
  }
  if (!/^[A-Za-z0-9]{4}$/.test(capCode)) {
    $('rsErr').textContent = '请输入 4 位图形数字字母验证码'; $('rsCaptchaCode').focus(); return;
  }
  var btn = $('rsSubmit'); btn.disabled = true; btn.textContent = '提交中…';
  try {
    await submitResetPw(email, code, pw, rsCaptchaToken, capCode, null);
    broadcastAuth('password_reset', '');
    toast('<span class="ck">✓</span><span>密码已重置，所有设备（含网页端）的旧登录态已退出，请用新密码登录</span>');
    $('ident').value = email;
    $('pw').value = '';
    showLogin();
    refreshLoginCaptcha(true);
  } catch (ex) {
    if (ex && ex.data && ex.data.code === 'human_verification_required') {
      var proof = await openHumanVerifyModal({
        purpose: 'reset_password',
        summary: ex.data.risk_summary || ex.message || '请先完成人机验证。',
        initialChallenge: ex.data.human_challenge || null
      });
      if (proof && proof.humanToken) {
        try {
          await submitResetPw(email, code, pw, rsCaptchaToken, capCode, proof);
          broadcastAuth('password_reset', '');
          toast('<span class="ck">✓</span><span>密码已重置，所有设备（含网页端）的旧登录态已退出，请用新密码登录</span>');
          $('ident').value = email;
          $('pw').value = '';
          showLogin();
          refreshLoginCaptcha(true);
          return;
        } catch (ex2) {
          $('rsErr').textContent = ex2.message || '重置失败';
          if (isCaptchaError(ex2)) refreshResetCaptcha(true);
        }
      } else {
        $('rsErr').textContent = '已取消人机验证';
      }
    } else {
      $('rsErr').textContent = ex.message || '重置失败';
      if (isCaptchaError(ex)) refreshResetCaptcha(true);
    }
  } finally {
    btn.disabled = false; btn.textContent = '确认重置密码';
  }
});

api('/api/auth/me', { credentials:'include', cache:'no-store' }).then(function(j){
  if (j && j.user) {
    var loggedOut = /[?&]logged_out=1\b/.test(location.search);
    if (!loggedOut && NEXT_URL) {
      location.replace(NEXT_URL);
      return;
    }
    showActive(j.user);
  } else {
    checkLoginRiskStatus(false);
  }
}).catch(function(ex){
  if (ex && ex.status === 401 && ex.data && ex.data.session_invalidated && ex.message) {
    toast('<span>' + esc(ex.message) + '</span>');
  }
  checkLoginRiskStatus(false);
});
document.addEventListener('visibilitychange', function(){
  if (document.hidden || $('activeBox').hidden) return;
  api('/api/auth/me', { credentials:'include', cache:'no-store' }).then(function(j){
    if (!j || !j.user) checkLoginRiskStatus(false);
  }).catch(function(ex){
    if (ex && ex.status === 401) {
      if (ex.message) toast('<span>' + esc(ex.message) + '</span>');
      checkLoginRiskStatus(false);
    }
  });
});
""" + ANNOUNCEMENT_JS

SIGNUP_BODY = r"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">Create Account</span>
      <h1><span class="grad">注册 OpenCELST</span></h1>
    </section>

    <div class="auth-wrap">
      <aside class="client-banner" id="clientAppBanner" role="region" aria-label="客户端下载推荐" hidden>
        <div class="client-banner-ico" aria-hidden="true">OC</div>
        <div class="client-banner-copy">
          <p class="client-banner-title">推荐使用 OpenCELST 客户端</p>
          <p class="client-banner-sub">原生录音评测、离线题包与通知体验更稳定</p>
        </div>
        <div class="client-banner-actions">
          <a class="client-banner-dl" id="clientBannerDownload" href="https://opencelst.cv/download" target="_blank" rel="noopener noreferrer">Download</a>
          <button class="client-banner-close" type="button" id="dismissClientBanner" aria-label="关闭横幅">×</button>
        </div>
      </aside>
      <section class="auth-card">
        <div class="auth-active" id="activeBox" hidden>
          <div class="auth-avatar" id="activeAvatar"></div>
          <div>
            <h2 id="activeName"></h2>
            <p class="auth-uid" id="activeUid"></p>
          </div>
          <p class="auth-sub" style="margin-bottom:0">当前已有登录账号，仅支持单账号在线。注册新账号前请先退出。</p>
          <div class="auth-active-btns">
            <a class="btn btn-primary" id="continueBtn" href="https://app.opencelst.cv/">进入在线测评</a>
            <button class="btn btn-ghost" type="button" id="logoutBtn">退出当前账号</button>
          </div>
        </div>

        <div class="auth-hv-gate" id="signupHvGate">
          <h2>安全人机验证</h2>
          <p class="auth-sub" style="margin:0">请先完成人机验证后再进入注册页面。</p>
          <div id="hvInline"></div>
          <div id="ts"></div>
          <div class="auth-links" style="justify-content:center;gap:6px">
            <span>已有账号？</span>
            <a id="toLoginGate" href="https://app.opencelst.cv/login">直接登录</a>
          </div>
        </div>

        <form class="auth-form" id="signupForm" novalidate hidden>
          <div class="auth-field">
            <label for="username">用户名（昵称）<small>2–24 位 · 区分大小写</small></label>
            <input class="auth-input" type="text" id="username" autocomplete="nickname" maxlength="24" required>
          </div>
          <div class="auth-field">
            <label for="pw">密码<small>6–72 位</small></label>
            <input class="auth-input" type="password" id="pw" autocomplete="new-password" maxlength="72" required>
          </div>
          <div class="auth-field">
            <label for="pw2">确认密码</label>
            <input class="auth-input" type="password" id="pw2" autocomplete="new-password" maxlength="72" required>
          </div>

          <div class="auth-field">
            <label for="captchaCode">图形验证码</label>
            <div class="auth-captcha-row">
              <input class="auth-input" type="text" id="captchaCode" maxlength="4" autocomplete="off" spellcheck="false" autocapitalize="characters" placeholder="4 位字符" required>
              <div class="auth-captcha-box" id="captchaBtn" role="img" aria-label="图形验证码">
                <img id="captchaImg" alt="4 位图形验证码">
              </div>
            </div>
          </div>

          <div class="auth-opt">
            <div class="auth-opt-head">
              <strong>绑定邮箱（非强制，建议填写）</strong>
              <span>支持找回密码</span>
            </div>
            <p class="auth-opt-note">一邮箱一用户（按归一化主邮箱判定，Gmail 点号与 googlemail.com、Outlook/Hotmail/Live、163/126/yeah.net 等视为同一邮箱），使用兑换码开通 Premium 前须先绑定邮箱。不支持子域名、临时/批量、+ 别名及 QQ 英文/Foxmail/手机号别名（QQ 请用纯数字 QQ 号邮箱）；若未绑定邮箱，忘记密码将<strong>无法找回账号</strong>。</p>
            <div class="auth-field">
              <input class="auth-input" type="email" id="email" placeholder="name@example.com（可选）" autocomplete="email" maxlength="120">
            </div>
            <div class="auth-row" id="codeRow" hidden>
              <input class="auth-input" type="text" id="emailCode" inputmode="numeric" maxlength="6" placeholder="6 位验证码">
              <button class="auth-code-btn" type="button" id="sendCodeBtn">发送验证码</button>
            </div>
          </div>

          <div class="auth-field">
            <label for="inviteCode">邀请码<small>可选 · 非 Premium 兑换码</small></label>
            <input class="auth-input" type="text" id="inviteCode" maxlength="20" autocomplete="off" spellcheck="false" autocapitalize="characters" placeholder="INV-XXXX-XXXX（可选）">
          </div>

          <div class="hp" aria-hidden="true"><label>Website<input type="text" id="website" tabindex="-1" autocomplete="off"></label></div>
          <div class="auth-err" id="err" role="alert"></div>
          <button class="btn btn-primary auth-submit" type="submit" id="submitBtn">注册并登录</button>
          <div class="auth-links" style="justify-content:center;gap:6px">
            <span>已有账号？</span>
            <a id="toLogin" href="https://app.opencelst.cv/login">直接登录</a>
          </div>
        </form>
      </section>
    </div>
  </div>

  <div class="oc-alert-bg" id="hvModal" role="dialog" aria-modal="true" aria-labelledby="hvModalTitle" aria-describedby="hvModalDesc" hidden>
    <div class="oc-hv-modal">
      <div class="oc-hv-body">
        <h3 id="hvModalTitle">安全人机验证</h3>
        <p id="hvModalDesc">检测到当前网络或操作存在风险，请先完成人机验证。</p>
        <div id="hvModalSlider"></div>
      </div>
      <div class="oc-hv-acts">
        <button class="oc-hv-cancel" type="button" id="hvModalCancel">取消</button>
      </div>
    </div>
  </div>

  <div class="oc-alert-bg" id="noEmailAlert" role="alertdialog" aria-modal="true" aria-labelledby="neTitle" aria-describedby="neMsg" hidden>
    <div class="oc-alert">
      <div class="oc-alert-body">
        <h3 id="neTitle">未绑定邮箱提醒</h3>
        <p id="neMsg">注册时未绑定邮箱，如果将来忘记密码，你将<strong>永远失去该账号的访问权限，无法找回</strong>。确定暂不绑定并继续注册吗？</p>
      </div>
      <div class="oc-alert-acts">
        <button class="oc-alert-btn cancel" type="button" id="neBind">去绑定邮箱</button>
        <button class="oc-alert-btn danger" type="button" id="neProceed">仍要注册</button>
      </div>
    </div>
  </div>
</main>"""

SIGNUP_JS = AUTH_JS_HELPERS + r"""
$('toLogin').href = withNext('https://app.opencelst.cv/login');
if ($('toLoginGate')) $('toLoginGate').href = withNext('https://app.opencelst.cv/login');
$('continueBtn').href = NEXT_URL;

var tsToken = '';
var tsWidget = null;
var signupHumanToken = '';
var captchaToken = '';
var captchaProof = '';
var cachedChallenge = null;

var hvSlider = mountHumanSlider($('hvInline'), {
  purpose: 'register',
  onVerified: function(tok){
    signupHumanToken = tok || '';
    if (signupHumanToken) {
      $('signupHvGate').hidden = true;
      $('signupForm').hidden = false;
      if (!captchaToken) refreshCaptcha();
    }
  },
  onReset: function(){ signupHumanToken = ''; }
});

function refreshCaptcha(){
  captchaProof = '';
  var btn = $('captchaBtn');
  var img = $('captchaImg');
  btn.classList.add('is-loading');
  return api('/api/auth/captcha?theme=' + encodeURIComponent(currentThemeName()), {
    credentials: 'include',
    cache: 'no-store'
  }).then(function(c){
    captchaToken = c.captcha_token || '';
    if (c.image_data_url) img.src = c.image_data_url;
    else if (c.image_b64) img.src = 'data:image/png;base64,' + c.image_b64;
    btn.classList.remove('is-loading');
    return c;
  }).catch(function(){
    btn.classList.remove('is-loading');
    return null;
  });
}
refreshCaptcha();

function refreshChallenge(){
  return api('/api/auth/challenge', { cache:'no-store' }).then(function(c){
    cachedChallenge = c; return c;
  }).catch(function(){ return null; });
}
refreshChallenge();

api('/api/auth/config').then(function(c){
  if (c && c.turnstile_enabled && c.turnstile_site_key) {
    var s = document.createElement('script');
    s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
    s.async = true;
    s.onload = function(){
      if (window.turnstile) {
        tsWidget = window.turnstile.render('#ts', {
          sitekey: c.turnstile_site_key,
          callback: function(t){ tsToken = t; },
          'expired-callback': function(){ tsToken = ''; }
        });
      }
    };
    document.head.appendChild(s);
  }
}).catch(function(){});

$('email').addEventListener('input', function(){
  $('codeRow').hidden = !$('email').value.trim();
});

function showActive(user){
  $('signupHvGate').hidden = true;
  $('signupForm').hidden = true;
  $('activeBox').hidden = false;
  syncClientBanner(true);
  $('activeName').textContent = user.username;
  $('activeUid').textContent = 'ID: ' + user.user_id;
  renderAvatarNode($('activeAvatar'), user);
}

$('logoutBtn').addEventListener('click', async function(){
  try { await api('/api/auth/logout', { method:'POST', credentials:'include', cache:'no-store' }); } catch (e) {}
  broadcastAuth('logout', '');
  clearCountdown($('sendCodeBtn'), '发送验证码', 'bind_signup', $('email').value.trim());
  $('activeBox').hidden = true;
  $('signupForm').hidden = true;
  $('signupHvGate').hidden = false;
  syncClientBanner(false);
  refreshCaptcha();
  hvSlider.reset();
  toast('<span class="ck">✓</span><span>已退出登录</span>');
});

restoreCountdown($('sendCodeBtn'), '发送验证码', 'bind_signup', $('email').value.trim());
$('email').addEventListener('input', function(){
  restoreCountdown($('sendCodeBtn'), '发送验证码', 'bind_signup', $('email').value.trim());
});

async function sendSignupOtp(email, proof){
  var capCode = $('captchaCode').value.trim().toUpperCase();
  var body = { email: email, purpose:'bind_signup', username: $('username').value.trim(), client_platform:'web' };
  if (captchaProof) {
    body.captcha_proof = captchaProof;
  } else {
    body.captcha_token = captchaToken;
    body.captcha_code = capCode;
  }
  if (proof && proof.humanToken) body.human_token = proof.humanToken;
  if (proof && proof.turnstileToken) body.turnstile = proof.turnstileToken;
  return api('/api/auth/email/send-code', {
    method:'POST',
    headers:{ 'Content-Type':'application/json' },
    body: JSON.stringify(body),
    credentials:'include',
    cache:'no-store'
  });
}

$('sendCodeBtn').addEventListener('click', async function(){
  var btn = $('sendCodeBtn');
  if (btn.disabled) return;
  $('err').textContent = '';
  var email = $('email').value.trim();
  if (!email) { $('err').textContent = '请先输入邮箱地址'; return; }
  var capCode = $('captchaCode').value.trim().toUpperCase();
  if (!captchaProof && !/^[A-Za-z0-9]{4}$/.test(capCode)) {
    $('err').textContent = '请先通过 4 位图形验证码验证后再发送验证码邮件';
    $('captchaCode').focus();
    return;
  }
  var prevText = btn.textContent || '发送验证码';
  btn.disabled = true; btn.textContent = '发送中…';
  try {
    var res = await sendSignupOtp(email, null);
    if (res && res.captcha_proof) captchaProof = res.captcha_proof;
    var cd = (res && res.resend_cooldown) || 60;
    startCountdown(btn, cd, '重新发送', 'bind_signup', email);
    toast('<span class="ck">✓</span><span>验证码已发送至邮箱，30 分钟内有效</span>');
  } catch (ex) {
    if (ex && ex.data && ex.data.code === 'human_verification_required') {
      var proof = await openHumanVerifyModal({
        purpose: 'send_code',
        summary: ex.data.risk_summary || ex.message || '请先完成人机验证。',
        initialChallenge: ex.data.human_challenge || null
      });
      if (proof && proof.humanToken) {
        try {
          var res2 = await sendSignupOtp(email, proof);
          if (res2 && res2.captcha_proof) captchaProof = res2.captcha_proof;
          var cd2 = (res2 && res2.resend_cooldown) || 60;
          startCountdown(btn, cd2, '重新发送', 'bind_signup', email);
          toast('<span class="ck">✓</span><span>验证码已发送至邮箱，30 分钟内有效</span>');
          return;
        } catch (ex2) {
          $('err').textContent = ex2.message || '发送失败';
          if (isCaptchaError(ex2)) { $('captchaCode').value = ''; refreshCaptcha(); }
          if (shouldStartOtpCooldown(ex2)) { startCountdown(btn, ex2.retryAfter, '重新发送', 'bind_signup', email); return; }
        }
      } else {
        $('err').textContent = '已取消人机验证';
      }
      btn.disabled = false; btn.textContent = prevText;
      return;
    }
    if (isCaptchaError(ex)) { $('captchaCode').value = ''; refreshCaptcha(); }
    $('err').textContent = ex.message || '发送失败';
    if (shouldStartOtpCooldown(ex)) {
      startCountdown(btn, ex.retryAfter, '重新发送', 'bind_signup', email);
    } else {
      btn.disabled = false; btn.textContent = prevText;
    }
  }
});

async function doSignup(){
  var btn = $('submitBtn');
  var username = $('username').value.trim();
  var pw = $('pw').value;
  var email = $('email').value.trim();
  var code = $('emailCode').value.trim();
  var capCode = $('captchaCode').value.trim().toUpperCase();
  btn.disabled = true; btn.textContent = '安全校验中…';
  $('err').textContent = '';
  try {
    var ch = cachedChallenge || await refreshChallenge();
    if (!ch || !ch.challenge) throw new Error('无法获取安全校验，请刷新重试');
    var nonce = await solvePow(ch.challenge, ch.difficulty || 16);
    cachedChallenge = null;
    btn.textContent = '正在注册…';
    var j = await api('/api/auth/register', {
      method:'POST',
      headers:{ 'Content-Type':'application/json' },
      body: JSON.stringify({
        username: username,
        password: pw,
        email: email || null,
        email_code: code || null,
        invite_code: ($('inviteCode') ? $('inviteCode').value.trim() : '') || null,
        captcha_token: captchaToken,
        captcha_code: capCode,
        captcha_proof: captchaProof || '',
        human_token: signupHumanToken,
        website: $('website').value,
        challenge: ch.challenge,
        nonce: nonce,
        turnstile: tsToken
      }),
      credentials:'include',
      cache:'no-store'
    });
    clearCountdown($('sendCodeBtn'), '发送验证码', 'bind_signup', email);
    broadcastAuth('login', j.user && j.user.user_id);
    toast('<span class="ck">✓</span><span>注册成功，ID: ' + esc(j.user.user_id) + '</span>');
    var welcomeUrl = NEXT_URL;
    try {
      var wu = new URL(NEXT_URL);
      wu.searchParams.set('welcome', '1');
      welcomeUrl = wu.toString();
    } catch (e) {}
    setTimeout(function(){ location.replace(welcomeUrl); }, 650);
  } catch (ex) {
    $('err').textContent = ex.message || '注册失败，请重试';
    btn.disabled = false; btn.textContent = '注册并登录';
    if (tsWidget !== null && window.turnstile) { try { window.turnstile.reset(tsWidget); } catch (e2) {} }
    tsToken = '';
    signupHumanToken = '';
    if (isCaptchaError(ex)) {
      $('captchaCode').value = '';
      refreshCaptcha();
    }
    hvSlider.reset(ex && ex.data && ex.data.human_challenge ? ex.data.human_challenge : null);
    if (ex && ex.data && ex.data.field === 'username') { $('username').focus(); }
    else if (ex && ex.data && ex.data.field === 'email') { $('email').focus(); }
    else if (ex && ex.data && ex.data.field === 'captcha') { $('captchaCode').focus(); }
    refreshChallenge();
  }
}

$('neBind').addEventListener('click', function(){
  $('noEmailAlert').hidden = true;
  $('codeRow').hidden = false;
  $('email').focus();
});
$('neProceed').addEventListener('click', function(){
  $('noEmailAlert').hidden = true;
  doSignup();
});

$('signupForm').addEventListener('submit', function(e){
  e.preventDefault();
  $('err').textContent = '';
  var username = $('username').value.trim();
  var pw = $('pw').value;
  var pw2 = $('pw2').value;
  var email = $('email').value.trim();
  var code = $('emailCode').value.trim();
  var capCode = $('captchaCode').value.trim();
  if (username.length < 2 || username.length > 24) { $('err').textContent = '用户名需为 2–24 个字符'; return; }
  if (/^\d{8}$/.test(username)) { $('err').textContent = '用户名不能为纯 8 位数字'; return; }
  if (pw.length < 6 || pw.length > 72) { $('err').textContent = '密码长度需为 6–72 个字符'; return; }
  if (pw !== pw2) { $('err').textContent = '两次输入的密码不一致'; return; }
  if (!/^[A-Za-z0-9]{4}$/.test(capCode)) { $('err').textContent = '请输入 4 位图形数字字母验证码'; $('captchaCode').focus(); return; }
  if (!signupHumanToken && !tsToken) { $('err').textContent = '请先拖动滑块完成人机验证'; return; }
  if (email) {
    if (!/^\d{6}$/.test(code)) { $('err').textContent = '请输入邮箱收到的 6 位验证码'; return; }
    doSignup();
  } else {
    $('noEmailAlert').hidden = false;
  }
});

api('/api/auth/me', { credentials:'include', cache:'no-store' }).then(function(j){
  if (j && j.user) showActive(j.user);
}).catch(function(){});
document.addEventListener('visibilitychange', function(){
  if (document.hidden || $('activeBox').hidden) return;
  api('/api/auth/me', { credentials:'include', cache:'no-store' }).then(function(j){
    if (!j || !j.user) {
      $('activeBox').hidden = true;
      if ($('signupHvGate') && !signupHumanToken) $('signupHvGate').hidden = false;
      else $('signupForm').hidden = false;
    }
  }).catch(function(ex){
    if (ex && ex.status === 401) {
      $('activeBox').hidden = true;
      if ($('signupHvGate') && !signupHumanToken) $('signupHvGate').hidden = false;
      else $('signupForm').hidden = false;
      if (ex.message) toast('<span>' + esc(ex.message) + '</span>');
    }
  });
});
""" + ANNOUNCEMENT_JS

ISSUE_GATE_BODY = r"""<main>
  <div class="wrap">
    <div class="card auth-gate-box">
      <div class="auth-spin" aria-hidden="true"></div>
      <h2 style="font-size:19px;font-weight:700;margin-bottom:8px">正在验证登录状态</h2>
      <p style="font-size:13.5px;color:var(--muted);line-height:1.6">问题反馈已整合至 OpenCELST 应用内，登录后自动跳转。</p>
      <noscript>
        <p style="margin-top:16px"><a class="btn btn-primary" href="https://app.opencelst.cv/login?next=https%3A%2F%2Fapp.opencelst.cv%2Fissue">前往登录</a></p>
      </noscript>
    </div>
  </div>
</main>"""

ISSUE_GATE_JS = r"""
window.addEventListener('pageshow', function(e){
  if (e.persisted) location.reload();
});
function targetAppIssueUrl(){
  var u = new URL('https://app.opencelst.cv/');
  u.searchParams.set('tab', 'issue');
  try {
    var q = new URLSearchParams(location.search);
    var t = q.get('ticket') || '';
    if (!t && location.hash) {
      var m = location.hash.match(/OC-[A-HJ-NP-Z2-9]{8}/);
      if (m) t = m[0];
    }
    if (/^OC-[A-HJ-NP-Z2-9]{8}$/.test(t)) u.searchParams.set('ticket', t);
  } catch (e) {}
  return u.toString();
}
function goLogin(){
  location.replace('https://app.opencelst.cv/login?next=' + encodeURIComponent(location.href));
}
fetch('https://api.opencelst.cv/api/auth/me', { credentials:'include', cache:'no-store' })
  .then(function(r){
    if (r.ok) { location.replace(targetAppIssueUrl()); }
    else { goLogin(); }
  })
  .catch(goLogin);
"""


# ---------------------------------------------------------------------------
# issue（私密反馈）
# ---------------------------------------------------------------------------

ISSUE_CSS = r"""
.tabs{display:flex;gap:4px;max-width:760px;margin:0 auto 16px;padding:4px;border:1px solid var(--line2);border-radius:14px;background:var(--surface)}
.tabs a{flex:1;text-align:center;height:40px;line-height:40px;border-radius:10px;font-size:14.5px;color:var(--muted);transition:background .2s,color .2s}
.tabs a[aria-current=page]{background:var(--bg2);color:var(--text);font-weight:600;box-shadow:0 1px 3px rgba(0,0,0,.12)}
.priv{display:flex;gap:10px;align-items:flex-start;max-width:760px;margin:0 auto 16px;padding:12px 14px;border-radius:14px;border:1px solid var(--line);background:var(--surface);font-size:13px;color:var(--muted)}
.priv svg{width:18px;height:18px;flex:none;margin-top:1px;fill:none;stroke:var(--g);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.priv b{color:var(--text);font-weight:600}
.view[hidden]{display:none}
.f{display:grid;gap:18px}
.f label.l{display:block;font-size:13.5px;font-weight:600;margin-bottom:6px}
.f label.l small{font-weight:400;color:var(--dim);margin-left:6px}
.f input[type=text],.f input[type=email],.f textarea{width:100%;font:inherit;font-size:15px;color:var(--text);background:var(--surface);border:1px solid var(--line2);border-radius:12px;padding:10px 12px;transition:border-color .2s,background .2s}
.f textarea{min-height:150px;resize:vertical;line-height:1.6}
.f input:focus,.f textarea:focus{outline:none;border-color:var(--cyan);background:var(--bg2)}
.f .cnt{font:12px var(--mono);color:var(--dim);text-align:right;margin-top:4px}
.f .row2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{position:relative}
.chip input{position:absolute;opacity:0;pointer-events:none}
.chip span{display:inline-flex;align-items:center;gap:6px;height:38px;padding:0 14px;border-radius:99px;border:1px solid var(--line2);background:var(--surface);font-size:14px;cursor:pointer;transition:border-color .2s,background .2s}
.chip input:checked+span{border-color:transparent;background:linear-gradient(var(--bg2),var(--bg2)) padding-box,var(--grad) border-box;font-weight:600}
.chk{display:flex;align-items:flex-start;gap:8px;font-size:13.5px;color:var(--muted);cursor:pointer}
.chk input{margin-top:4px;accent-color:var(--cyan);width:16px;height:16px}
.chk code{font:12px var(--mono);color:var(--text)}
.hp{position:absolute!important;left:-9999px!important;width:1px;height:1px;overflow:hidden}
.f .actions{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.f .actions .hint{font-size:12.5px;color:var(--dim);flex:1;min-width:200px}
.ferr{color:var(--r);font-size:13.5px;min-height:1em}
#ts{min-height:0}
.done{text-align:center}
.done .ok{width:56px;height:56px;margin:0 auto 12px;border-radius:50%;background:var(--grad);display:grid;place-items:center}
.done .ok svg{width:28px;height:28px;fill:none;stroke:#fff;stroke-width:3;stroke-linecap:round;stroke-linejoin:round}
.done h2{font-size:21px}
.done p{color:var(--muted);font-size:14px;margin-top:6px}
.cred{display:grid;gap:10px;margin:18px auto 0;max-width:520px;text-align:left}
.cred .k{font-size:12px;color:var(--dim)}
.codebox{display:flex;align-items:center;gap:8px;padding:8px 10px;border-radius:10px;background:var(--surface-2)}
.codebox code{flex:1;font:13.5px var(--mono);word-break:break-all}
.cp{min-height:32px;padding:2px 10px;border-radius:8px;border:1px solid var(--line2);background:var(--surface);font-size:12.5px;color:var(--muted);white-space:nowrap}
.warnbox{margin-top:16px;padding:10px 14px;border-radius:12px;border:1px solid var(--warn-line);background:var(--warn-bg);font-size:13px;text-align:left}
.done .btns{display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:18px}
.mine-stack{display:grid;gap:18px}
.panel-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin-bottom:14px;flex-wrap:wrap}
.panel-head h2{font-size:17px;font-weight:650;letter-spacing:-.01em;color:var(--text)}
.panel-count{font-size:12.5px;color:var(--dim);font-variant-numeric:tabular-nums;white-space:nowrap}
.panel-head-act{display:inline-flex;align-items:center;gap:6px;flex:none}
.mine-clear{min-height:44px;min-width:44px;padding:0 12px;border:0;border-radius:999px;background:transparent;color:var(--red);font:500 13px inherit;cursor:pointer;white-space:nowrap;transition:background .2s,transform .18s cubic-bezier(.34,1.56,.64,1);-webkit-tap-highlight-color:transparent;outline:none}
.mine-clear[hidden]{display:none}
.mine-clear:focus,.mine-clear:focus-visible{outline:none}
.mine-clear:active{transform:scale(.95);background:color-mix(in srgb,var(--red) 14%,transparent)}
.panel-desc{font-size:13px;color:var(--muted);line-height:1.5;margin:-8px 0 14px}
.mine-scroll{max-height:360px;overflow-y:auto;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;padding-right:4px;scrollbar-width:thin;scrollbar-color:var(--line2) transparent}
.mine-scroll::-webkit-scrollbar{width:5px}
.mine-scroll::-webkit-scrollbar-thumb{background:var(--line2);border-radius:99px}
.mine-scroll::-webkit-scrollbar-track{background:transparent}
.mine{list-style:none;display:grid;gap:10px}
.mine-item{display:flex;align-items:center;gap:4px;min-height:58px;padding:4px 6px 4px 0;border:1px solid var(--line);border-radius:16px;background:var(--surface);transition:border-color .2s,background .2s}
.mine-item a{flex:1;min-width:0;display:flex;align-items:center;gap:10px;min-height:50px;padding:8px 8px 8px 14px;border-radius:12px;transition:transform .18s cubic-bezier(.34,1.56,.64,1);-webkit-tap-highlight-color:transparent;outline:none}
.mine-item a:focus,.mine-item a:focus-visible{outline:none}
.mine-item a:active{transform:scale(.985)}
.mine .t{flex:1;min-width:0}
.mine .t b{display:block;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--text)}
.mine .t small{display:block;font:12px var(--mono);color:var(--dim);font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mine-end{display:inline-flex;align-items:center;gap:8px;flex:none}
.mine-item a .chev{width:16px;height:16px;flex:none;fill:none;stroke:var(--dim);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.mine-del{width:44px;height:44px;flex:none;display:grid;place-items:center;border:0;border-radius:999px;background:transparent;color:var(--dim);cursor:pointer;transition:color .2s,background .2s,transform .18s cubic-bezier(.34,1.56,.64,1);-webkit-tap-highlight-color:transparent;outline:none}
.mine-del:focus,.mine-del:focus-visible{outline:none}
.mine-del:active{transform:scale(.92);color:var(--red);background:color-mix(in srgb,var(--red) 14%,transparent)}
.mine-del svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.oc-alert-bg{position:fixed;inset:0;z-index:200;display:grid;place-items:center;padding:24px;background:rgba(0,0,0,.44);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
html[data-theme=light] .oc-alert-bg{background:rgba(0,0,0,.28)}
.oc-alert-bg[hidden]{display:none}
.oc-alert{width:min(320px,100%);border-radius:22px;overflow:hidden;background:var(--surface-2);border:1px solid var(--glass-border);backdrop-filter:saturate(180%) blur(34px);-webkit-backdrop-filter:saturate(180%) blur(34px);box-shadow:inset 0 1px 0 var(--glass-sheen),0 24px 60px -18px rgba(0,0,0,.45);text-align:center}
.oc-alert-body{padding:20px 18px 18px}
.oc-alert-body h3{font-size:17px;font-weight:650;line-height:1.35;color:var(--text)}
.oc-alert-body p{font-size:13.5px;line-height:1.55;color:var(--muted);margin-top:8px;word-break:break-word}
.oc-alert-acts{display:grid;grid-template-columns:1fr 1fr;border-top:1px solid var(--line)}
.oc-alert-btn{min-height:48px;padding:0 12px;border:0;background:transparent;font:inherit;font-size:16px;cursor:pointer;transition:background .15s;-webkit-tap-highlight-color:transparent;outline:none}
.oc-alert-btn:focus,.oc-alert-btn:focus-visible{outline:none}
.oc-alert-btn+.oc-alert-btn{border-left:1px solid var(--line)}
.oc-alert-btn.cancel{color:var(--blue);font-weight:500}
.oc-alert-btn.danger{color:var(--red);font-weight:600}
.oc-alert-btn:active{background:color-mix(in srgb,var(--text) 8%,transparent)}
.status-pill{font-family:var(--font);font-weight:600;font-size:12px;padding:3px 10px;line-height:1.4;letter-spacing:.01em;flex:none;transition:background-color .2s,border-color .2s,color .2s}
.status-pill.ok{color:var(--green);background:color-mix(in srgb,var(--green) 16%,transparent);border-color:color-mix(in srgb,var(--green) 38%,transparent)}
.status-pill.ok i{background:var(--green);box-shadow:0 0 0 3px color-mix(in srgb,var(--green) 22%,transparent)}
html[data-theme=light] .status-pill.ok{color:color-mix(in srgb,var(--green) 72%,var(--text));background:color-mix(in srgb,var(--green) 14%,transparent);border-color:color-mix(in srgb,var(--green) 36%,transparent)}
.status-pill.wait{color:var(--orange);background:color-mix(in srgb,var(--orange) 15%,transparent);border-color:color-mix(in srgb,var(--orange) 34%,transparent)}
.status-pill.wait i{background:var(--orange)}
html[data-theme=light] .status-pill.wait{color:color-mix(in srgb,var(--orange) 76%,var(--text));background:color-mix(in srgb,var(--orange) 13%,transparent);border-color:color-mix(in srgb,var(--orange) 34%,transparent)}
.status-pill.info{color:var(--blue);background:color-mix(in srgb,var(--blue) 15%,transparent);border-color:color-mix(in srgb,var(--blue) 34%,transparent)}
.status-pill.info i{background:var(--blue)}
html[data-theme=light] .status-pill.info{color:var(--blue);background:color-mix(in srgb,var(--blue) 11%,transparent);border-color:color-mix(in srgb,var(--blue) 30%,transparent)}
.status-pill.mute{color:var(--muted);background:var(--surface-2);border-color:var(--line2)}
.status-pill.mute i{background:var(--dim)}
.lookup{display:grid;grid-template-columns:1fr 1.4fr auto;gap:10px;align-items:end}
.lookup .btn{min-height:44px;min-width:76px}
.sub{font-size:13px;font-weight:600;color:var(--muted);margin:26px 0 10px;letter-spacing:.04em}
.chat-card{padding:0;overflow:hidden;display:flex;flex-direction:column}
.chat-state{padding:28px 24px}
.chat-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 18px;border-bottom:1px solid var(--line);background:var(--surface);flex-wrap:wrap}
.chat-head-left{display:flex;align-items:center;gap:10px;min-width:0;flex:1}
.chat-back{width:40px;height:40px;flex:none;display:grid;place-items:center;border-radius:999px;border:1px solid var(--glass-border);background:var(--surface-2);color:var(--text);transition:transform .18s cubic-bezier(.34,1.56,.64,1),background .2s;-webkit-tap-highlight-color:transparent;outline:none}
.chat-back:focus,.chat-back:focus-visible{outline:none}
.chat-back:active{transform:scale(.94)}
.chat-back svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.chat-title-wrap{min-width:0;flex:1}
.chat-title-wrap h2{font-size:17px;font-weight:650;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chat-title-wrap small{display:block;font:12px var(--mono);color:var(--dim);margin-top:2px;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.th-meta{display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap;flex:none}
.th-refresh{border-radius:99px;-webkit-tap-highlight-color:transparent;outline:none;min-height:36px;padding:0 14px}
.th-refresh:focus,.th-refresh:focus-visible{outline:none}
.chat-body{flex:1 1 auto;min-height:0;height:clamp(420px,56vh,640px);overflow-y:auto;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;padding:18px;display:flex;flex-direction:column;gap:14px;background:color-mix(in srgb,var(--bg) 42%,transparent);scrollbar-width:thin;scrollbar-color:var(--line2) transparent}
.chat-body::-webkit-scrollbar{width:5px}
.chat-body::-webkit-scrollbar-thumb{background:var(--line2);border-radius:99px}
.chat-body::-webkit-scrollbar-track{background:transparent}
.chat-row{display:flex;align-items:flex-start;gap:10px;max-width:86%}
.chat-row.in{align-self:flex-start}
.chat-row.out{align-self:flex-end;flex-direction:row-reverse}
.chat-av{width:32px;height:32px;flex:none;border-radius:11px;display:flex;align-items:center;justify-content:center;padding:3px;background:var(--bg2);border:1px solid var(--glass-border);box-shadow:inset 0 1px 0 var(--glass-sheen),0 4px 12px -4px rgba(0,0,0,.36);overflow:hidden;margin-top:2px}
html[data-theme=light] .chat-av{border-color:var(--line);box-shadow:0 2px 10px -4px rgba(0,0,0,.14)}
.chat-av .logo{width:100%;height:100%;display:block;flex:none}
.chat-col{display:flex;flex-direction:column;gap:4px;min-width:0}
.chat-row.in .chat-col{align-items:flex-start}
.chat-row.out .chat-col{align-items:flex-end}
.chat-meta{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--dim);padding:0 4px;font-variant-numeric:tabular-nums}
.chat-meta b{color:var(--text);font-weight:600}
.chat-meta .tag{display:inline-flex;align-items:center;justify-content:center;height:18px;padding:0 7px;border-radius:99px;background:var(--grad);color:#fff;font-family:"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Noto Sans CJK SC","Noto Sans SC",var(--font);font-size:10px;font-weight:600;line-height:1;letter-spacing:0;text-align:center;white-space:nowrap;flex:none}
.bubble{padding:11px 15px;font-size:14.5px;line-height:1.58;white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere}
.bubble.in{border-radius:6px 18px 18px 18px;color:var(--text);background:var(--surface-2);border:1px solid var(--glass-border);box-shadow:inset 0 1px 0 var(--glass-sheen),0 4px 14px -10px rgba(0,0,0,.35)}
html[data-theme=light] .bubble.in{background:var(--bg2);border-color:var(--line);box-shadow:0 2px 10px -6px rgba(0,0,0,.18)}
.bubble.out{border-radius:18px 18px 6px 18px;color:#fff;background:linear-gradient(180deg,rgba(255,255,255,.16) 0%,rgba(255,255,255,0) 45%),var(--blue);box-shadow:inset 0 1px 0 rgba(255,255,255,.26),0 6px 18px -10px var(--pri-shadow)}
.chat-sys{align-self:center;max-width:92%;text-align:center;font-size:12.5px;color:var(--dim);padding:6px 14px;border-radius:99px;background:var(--surface);border:1px solid var(--line);margin-top:4px}
.chat-foot{padding:12px 16px 14px;border-top:1px solid var(--line);background:var(--surface)}
.chat-composer{display:flex;align-items:flex-end;gap:10px}
.chat-input{flex:1;min-width:0;min-height:44px;height:44px;max-height:120px;padding:10px 16px;border-radius:22px;border:1px solid var(--line2);background:var(--bg2);color:var(--text);font:inherit;font-size:15px;line-height:1.45;resize:none;overflow-y:auto;transition:border-color .2s,background .2s;-webkit-tap-highlight-color:transparent;outline:none}
.chat-input::placeholder{color:var(--dim)}
.chat-input:focus,.chat-input:focus-visible{outline:none;border-color:var(--blue)}
.chat-send{flex:none;min-width:72px;height:44px;padding:0 18px;border-radius:999px;-webkit-tap-highlight-color:transparent;outline:none}
.chat-send:focus,.chat-send:focus-visible{outline:none}
.chat-foot-meta{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:6px;padding:0 6px;min-height:18px}
.chat-foot-meta .ferr{font-size:12.5px;min-height:0}
.chat-privacy-hint{font-size:12px;color:var(--dim);margin-left:auto;white-space:nowrap}
.chat-closed{text-align:center;font-size:13px;color:var(--dim);padding:4px 0}
.chat-closed a{color:var(--cyan);text-decoration:underline;text-underline-offset:2px}
.mail-card{margin:18px auto 0;display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;background:var(--surface);border:1px solid var(--glass-border);backdrop-filter:saturate(180%) blur(28px);-webkit-backdrop-filter:saturate(180%) blur(28px)}
.mail-card .mc-txt{flex:1;min-width:240px}
.mail-card h2{font-size:16px;font-weight:650;margin-bottom:4px}
.mail-card p{font-size:13.5px;color:var(--muted);line-height:1.6}
.mail-card .mc-act{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.mail-card .mc-act .btn{min-width:44px;min-height:44px}
.nav .wrap{gap:12px}
.brand.nav-crumb{min-width:0;flex:1;overflow:hidden;gap:8px}
.brand-home{display:inline-flex;align-items:center;gap:10px;flex:none;white-space:nowrap;-webkit-tap-highlight-color:transparent;outline:none}
.brand.nav-crumb .sl{flex:none}
.crumb-root{flex:none;white-space:nowrap;pointer-events:none;transition:color .2s;-webkit-tap-highlight-color:transparent;outline:none}
html.thread-mode .crumb-root{pointer-events:auto;cursor:pointer}
.crumb-root:focus,.crumb-root:focus-visible,.brand-home:focus,.brand-home:focus-visible{outline:none}
.crumb-issue-sl[hidden],.crumb-issue[hidden]{display:none}
.crumb-issue{min-width:0;flex:0 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text) !important;font-weight:600 !important}
.nav-right{flex:none}
html.thread-mode,html.thread-mode body{height:100vh;height:100dvh;max-height:100dvh;overflow:hidden}
html.thread-mode .nav{flex:none;background:var(--nav-bg);backdrop-filter:saturate(180%) blur(28px);-webkit-backdrop-filter:saturate(180%) blur(28px);border-color:var(--line);box-shadow:inset 0 1px 0 var(--glass-sheen),0 8px 24px -16px rgba(0,0,0,.28)}
html.thread-mode main{flex:1 1 auto;min-height:0;padding:0;display:flex;flex-direction:column;overflow:hidden}
html.thread-mode main>.wrap{flex:1 1 auto;min-height:0;max-width:none;width:100%;padding:0;display:flex;flex-direction:column;overflow:hidden}
html.thread-mode .hero,html.thread-mode .tabs,html.thread-mode .priv,html.thread-mode #off,html.thread-mode .mail-card,html.thread-mode footer{display:none !important}
html.thread-mode #v-thread{flex:1 1 auto;min-height:0;max-width:none;width:100%;margin:0;display:flex;flex-direction:column;overflow:hidden}
html.thread-mode #v-thread[hidden]{display:none !important}
html.thread-mode .chat-card{flex:1 1 auto;min-height:0;border:0;border-radius:0;background:transparent;box-shadow:none}
html.thread-mode .chat-state{max-width:680px;width:100%;margin:auto;padding:32px 24px}
html.thread-mode .chat-head{flex:none;padding:10px max(20px,calc((100% - 920px)/2));border-bottom:1px solid var(--line);background:var(--surface);backdrop-filter:saturate(180%) blur(24px);-webkit-backdrop-filter:saturate(180%) blur(24px)}
html.thread-mode .chat-body{flex:1 1 auto;height:auto;min-height:0;max-height:none;padding:20px max(20px,calc((100% - 920px)/2)) 24px;background:transparent}
html.thread-mode .chat-row{max-width:min(78%,680px)}
html.thread-mode .chat-foot{flex:none;padding:12px max(20px,calc((100% - 920px)/2)) calc(12px + env(safe-area-inset-bottom));border-top:1px solid var(--line);background:var(--nav-bg);backdrop-filter:saturate(180%) blur(28px);-webkit-backdrop-filter:saturate(180%) blur(28px);box-shadow:inset 0 1px 0 var(--glass-sheen)}
html.thread-mode .toast{bottom:calc(96px + env(safe-area-inset-bottom))}
@media (prefers-reduced-transparency:reduce){.mail-card{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}.chat-head,.chat-foot,html.thread-mode .nav,html.thread-mode .chat-head,html.thread-mode .chat-foot{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}.oc-alert-bg{backdrop-filter:none;-webkit-backdrop-filter:none}.oc-alert{backdrop-filter:none;-webkit-backdrop-filter:none;background:var(--bg2)}}
@media (prefers-reduced-motion:reduce){.mine-item,.mine-item a,.mine-del,.mine-clear,.oc-alert-btn,.chat-back,.status-pill,.crumb-root{transition:none}.mine-item a:active,.mine-del:active,.mine-clear:active,.chat-back:active{transform:none}}
@media (hover:hover) and (pointer:fine){.mine-item:hover{border-color:var(--line2);background:var(--surface-2)}.mine-del:hover{color:var(--red);background:color-mix(in srgb,var(--red) 12%,transparent)}.mine-clear:hover{background:color-mix(in srgb,var(--red) 10%,transparent)}.oc-alert-btn:hover{background:color-mix(in srgb,var(--text) 6%,transparent)}.chat-back:hover{background:var(--surface)}.tabs a:hover{color:var(--text)}.cp:hover{color:var(--text)}html.thread-mode .crumb-root:hover{color:var(--text)}}
@media (max-width:720px){.brand.nav-crumb{font-size:15px;gap:6px}.brand-home{gap:7px}.f .row2,.lookup{grid-template-columns:1fr}.lookup .btn{width:100%}.f .actions .btn{width:100%;height:48px}.mine-scroll{max-height:320px}.chat-head{padding:12px 14px}.chat-back{width:44px;height:44px}.th-refresh{min-height:44px;min-width:64px}.chat-body{height:clamp(380px,54vh,560px);min-height:360px;padding:14px 12px;gap:12px}.chat-row{max-width:92%}.chat-foot{padding:10px 12px 12px}.chat-input{font-size:15px;padding:10px 14px}.chat-send{min-width:68px;padding:0 16px}.mail-card .mc-act{width:100%}.mail-card .mc-act .btn{flex:1 1 auto}html.thread-mode .chat-head{padding:10px 14px}html.thread-mode .chat-body{padding:14px 12px 18px;gap:12px}html.thread-mode .chat-row{max-width:92%}html.thread-mode .chat-foot{padding:10px 12px calc(10px + env(safe-area-inset-bottom))}html.thread-mode .toast{bottom:calc(90px + env(safe-area-inset-bottom))}}
@media (max-width:520px){html.thread-mode .brand-name{display:none}}
"""

ISSUE_BODY = r"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">Feedback</span>
      <h1><span class="grad">问题反馈</span></h1>
      <p class="lead">遇到 bug、题目有错或者有建议？直接告诉我们。</p>
    </section>

    <nav class="tabs" aria-label="反馈">
      <a href="#/new" data-tab="new">提交反馈</a>
      <a href="#/mine" data-tab="mine">我的反馈</a>
    </nav>
    <div class="priv"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/></svg>
      <div><b>私密提交：只有开发者能看到你的反馈。</b>本站不公开展示任何人的反馈。提交后你会拿到一个工单号和查看密钥，凭它们查看开发者的回复。</div></div>
    <div class="notice" id="off" hidden>反馈表单暂时关闭，请直接发送邮件至 <!--email_off--><a class="mail-link" href="mailto:support@opencelst.cv">support@opencelst.cv</a><!--/email_off-->。</div>

    <!-- 提交 -->
    <section class="view narrow" id="v-new" hidden>
      <form class="card f" id="form" novalidate>
        <div>
          <label class="l">分类</label>
          <div class="chips" role="radiogroup" aria-label="分类">
            <label class="chip"><input type="radio" name="category" value="bug" checked><span>🐞 Bug</span></label>
            <label class="chip"><input type="radio" name="category" value="paper"><span>📝 题目纠错</span></label>
            <label class="chip"><input type="radio" name="category" value="feature"><span>💡 功能建议</span></label>
            <label class="chip"><input type="radio" name="category" value="other"><span>💬 其他</span></label>
          </div>
        </div>
        <div>
          <label class="l" for="title">标题<small>4–80 字</small></label>
          <input type="text" id="title" maxlength="80" autocomplete="off" required>
        </div>
        <div id="paperRow" hidden>
          <label class="l" for="paper">卷号 / 题目位置<small>可选</small></label>
          <input type="text" id="paper" maxlength="40" placeholder="例如：2024 广东卷 · Part B 第 3 问" autocomplete="off">
        </div>
        <div>
          <label class="l" for="body">描述<small>10–5000 字</small></label>
          <textarea id="body" maxlength="5000" required></textarea>
          <div class="cnt"><span id="cnt">0</span> / 5000</div>
        </div>
        <div class="row2">
          <div>
            <label class="l" for="nickname">昵称<small>可选</small></label>
            <input type="text" id="nickname" maxlength="24" placeholder="匿名用户" autocomplete="nickname">
          </div>
          <div>
            <label class="l" for="contact">联系方式<small>可选 · 邮箱或微信</small></label>
            <input type="text" id="contact" maxlength="100" placeholder="方便我们追问细节" autocomplete="email">
          </div>
        </div>
        <label class="chk"><input type="checkbox" id="dev" checked><span>附带设备信息，方便排查：<code id="devPrev"></code></span></label>
        <div class="hp" aria-hidden="true"><label>网站<input type="text" id="website" tabindex="-1" autocomplete="off"></label></div>
        <div id="ts"></div>
        <div class="ferr" id="ferr" role="alert"></div>
        <div class="actions">
          <span class="hint">反馈只有开发者能看到。联系方式只保存在我们的服务器上，不会公开。请不要填写身份证号、考号、学校等个人信息。</span>
          <button class="btn btn-primary" type="submit" id="submit">提交反馈</button>
        </div>
      </form>
      <div class="card done" id="done" hidden></div>
    </section>

    <!-- 我的反馈 -->
    <section class="view narrow" id="v-mine" hidden>
      <div class="mine-stack">
        <section class="card mine-panel" aria-label="本设备提交过的反馈">
          <div class="panel-head">
            <h2>本设备提交过的反馈</h2>
            <div class="panel-head-act">
              <span class="panel-count" id="mineCount" hidden></span>
              <button class="mine-clear" type="button" id="mineClear" hidden>清空记录</button>
            </div>
          </div>
          <div class="mine-scroll">
            <ul class="mine" id="mineList"></ul>
          </div>
        </section>
        <section class="card lookup-panel" aria-label="工单查询">
          <div class="panel-head">
            <h2>工单查询</h2>
          </div>
          <p class="panel-desc">换设备或清除浏览器数据后，凭工单号与查看密钥找回对话记录。</p>
          <form class="f lookup" id="lookup" novalidate>
            <div><label class="l" for="lkT">工单号</label><input type="text" id="lkT" placeholder="OC-XXXXXXXX" autocomplete="off" spellcheck="false"></div>
            <div><label class="l" for="lkK">查看密钥</label><input type="text" id="lkK" autocomplete="off" spellcheck="false"></div>
            <button class="btn btn-primary" type="submit">查询</button>
          </form>
          <div class="ferr" id="lkErr" role="alert" style="margin-top:8px"></div>
        </section>
      </div>
    </section>

    <!-- 详情 -->
    <section class="view narrow" id="v-thread" hidden>
      <div class="card chat-card" id="thread"></div>
    </section>

    <!-- 邮件备选 -->
    <section class="card narrow mail-card" aria-label="邮件联系">
      <div class="mc-txt">
        <h2>邮件备选通道</h2>
        <p>需要附带截图、录音，或有合作与安全相关事宜？可直接发邮件至 <!--email_off--><a class="mail-link" href="mailto:support@opencelst.cv">support@opencelst.cv</a><!--/email_off-->。</p>
      </div>
      <div class="mc-act">
        <!--email_off--><a class="btn btn-primary" href="mailto:support@opencelst.cv"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="m4 7 8 6 8-6"/></svg><span>发送邮件</span></a><!--/email_off-->
        <button class="btn btn-ghost" type="button" data-cp="support@opencelst.cv" data-cp-label="复制邮箱" data-cp-toast="已复制 support@opencelst.cv"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg><span>复制邮箱</span></button>
      </div>
    </section>
  </div>
  <div class="oc-alert-bg" id="ocAlert" role="alertdialog" aria-modal="true" aria-labelledby="ocAlertTitle" aria-describedby="ocAlertMsg" hidden>
    <div class="oc-alert">
      <div class="oc-alert-body">
        <h3 id="ocAlertTitle"></h3>
        <p id="ocAlertMsg"></p>
      </div>
      <div class="oc-alert-acts">
        <button class="oc-alert-btn cancel" type="button" id="ocAlertCancel">取消</button>
        <button class="oc-alert-btn danger" type="button" id="ocAlertOk">删除</button>
      </div>
    </div>
  </div>
</main>"""

ISSUE_JS = r"""
var STORE = 'oc-feedback-tickets';
var CAT_PH = {
  bug: '发生了什么？怎么操作能复现？\n例如：\n1. 打开 Part B 第 3 问\n2. 点击播放\n3. 没有声音（耳机和外放都试过）',
  paper: '哪一道题、哪里有错？正确的应该是什么？',
  feature: '你希望增加什么功能？它能帮你解决什么问题？',
  other: '想说什么都可以。'
};
var STATUS = {
  received: ['info', '已收到'], open: ['wait', '处理中'], replied: ['ok', '已回复'],
  resolved: ['ok', '已解决'], not_planned: ['mute', '暂不处理']
};
function resolveStatus(status, messages){
  var raw = status || 'received';
  if (raw === 'resolved' || raw === 'not_planned') return raw;
  var hasDev = Array.isArray(messages) && messages.some(function(m){ return m && m.role === 'maintainer'; });
  if (hasDev) return 'replied';
  return STATUS[raw] ? raw : 'received';
}
function statusPillHtml(status, ticket){
  var key = STATUS[status] ? status : 'received';
  var st = STATUS[key];
  var attr = ticket ? (' data-ticket-status="' + esc(ticket) + '"') : '';
  return '<span class="pill status-pill ' + st[0] + '"' + attr + ' data-status="' + esc(key) + '"><i></i>' + st[1] + '</span>';
}
var cfg = { turnstile_enabled:false, turnstile_site_key:'', feedback_enabled:true };
var openedAt = Date.now(), tsWidget = null, tsToken = '';

function loadTickets(){ try { var a = JSON.parse(localStorage.getItem(STORE) || '[]'); return Array.isArray(a) ? a : []; } catch (e) { return []; } }
function saveTickets(a){ try { localStorage.setItem(STORE, JSON.stringify((Array.isArray(a) ? a : []).slice(0, 50))); } catch (e) {} }
function saveTicket(t, opts){
  opts = opts || {};
  var a = loadTickets(), idx = -1, prev = null;
  for (var i = 0; i < a.length; i++) {
    if (a[i] && a[i].ticket === t.ticket) { idx = i; prev = a[i]; break; }
  }
  var merged = prev ? {
    ticket: t.ticket,
    key: t.key || prev.key || '',
    title: t.title || prev.title || '',
    at: t.at || prev.at || '',
    status: t.status || prev.status || '',
    statusAt: t.statusAt != null ? t.statusAt : (prev.statusAt || 0)
  } : {
    ticket: t.ticket,
    key: t.key || '',
    title: t.title || '',
    at: t.at || '',
    status: t.status || '',
    statusAt: t.statusAt || 0
  };
  if (opts.keepOrder && idx >= 0) {
    a[idx] = merged;
  } else {
    if (idx >= 0) a.splice(idx, 1);
    a.unshift(merged);
  }
  saveTickets(a);
}
function removeTicket(ticket){
  var before = loadTickets();
  var next = before.filter(function(x){ return x && x.ticket !== ticket; });
  if (next.length === before.length) return { removed:false, remaining:next };
  saveTickets(next);
  try {
    fetch('https://api.opencelst.cv/api/community/feedback/' + encodeURIComponent(ticket), {
      method: 'DELETE',
      credentials: 'include'
    }).catch(function(){});
  } catch (e) {}
  return { removed:true, remaining:next };
}
function clearTickets(){
  var n = loadTickets().length;
  try { localStorage.removeItem(STORE); } catch (e) { saveTickets([]); }
  try {
    fetch('https://api.opencelst.cv/api/community/feedback', {
      method: 'DELETE',
      credentials: 'include'
    }).catch(function(){});
  } catch (e) {}
  return n;
}
function findKey(ticket){ var x = loadTickets().filter(function(t){ return t.ticket === ticket; })[0]; return x ? x.key : ''; }
function shareLink(t, k){ return location.origin + location.pathname + '#/t/' + t + '/' + encodeURIComponent(k); }

// ---------- router ----------
var BASE_TITLE = '问题反馈 · OpenCELST';
function setThreadChrome(isThread, issueTitle){
  document.documentElement.classList.toggle('thread-mode', !!isThread);
  var sl = $('navIssueSl'), el = $('navIssueTitle'), pg = $('navPg');
  if (isThread) {
    var label = String(issueTitle || '').trim();
    if (sl) sl.hidden = !label;
    if (el) {
      el.hidden = !label;
      el.textContent = label;
      if (label) el.setAttribute('title', label);
      else el.removeAttribute('title');
    }
    if (pg) pg.setAttribute('aria-label', '返回问题反馈');
    document.title = label ? (label + ' · ' + BASE_TITLE) : BASE_TITLE;
  } else {
    if (sl) sl.hidden = true;
    if (el) { el.hidden = true; el.textContent = ''; el.removeAttribute('title'); }
    if (pg) pg.removeAttribute('aria-label');
    document.title = BASE_TITLE;
  }
}
function route(){
  var h = location.hash || '#/new', m;
  var view = 'new';
  if (h === '#/mine') view = 'mine';
  else if ((m = h.match(/^#\/t\/(OC-[A-Z0-9]{8})(?:\/(.+))?$/))) {
    view = 'thread';
    var cached = loadTickets().filter(function(t){ return t.ticket === m[1]; })[0] || null;
    var key = m[2] ? decodeURIComponent(m[2]) : findKey(m[1]);
    if (m[2]) { saveTicket({ ticket:m[1], key:key, title: (cached && cached.title) || '', at:'' }); history.replaceState(history.state, '', '#/t/' + m[1]); }
    setThreadChrome(true, (cached && cached.title) || m[1]);
    showThread(m[1], key);
  }
  if (view !== 'thread') {
    curThread = '';
    curThreadKey = '';
    setThreadChrome(false);
    if (typeof onScroll === 'function') onScroll();
  }
  ['new', 'mine', 'thread'].forEach(function(v){ $('v-' + v).hidden = v !== view; });
  document.querySelectorAll('.tabs a').forEach(function(a){
    var on = a.dataset.tab === view || (view === 'thread' && a.dataset.tab === 'mine');
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  if (view === 'mine') renderMine();
  if (view === 'new' && !$('done').hidden && h === '#/new') resetForm();
}
addEventListener('hashchange', route);

// ---------- form ----------
var form = $('form');
function cat(){ var c = form.querySelector('input[name=category]:checked'); return c ? c.value : 'bug'; }
function syncCat(){ $('body').placeholder = CAT_PH[cat()]; $('paperRow').hidden = cat() !== 'paper'; }
form.addEventListener('change', function(e){ if (e.target.name === 'category') syncCat(); });
$('body').addEventListener('input', function(){ $('cnt').textContent = $('body').value.length; });
// Chrome 系浏览器启用 UA 精简（UA Reduction）后，UA 里的系统版本被冻结：
// Android 恒为 "Android 10; K"，Windows 恒为 "Windows NT 10.0"，MacOS 恒为 "10_15_7"。
// 真实版本 / 机型只能从 UA Client Hints 高熵值（platformVersion / model / fullVersionList）拿到。
function majorOf(v){ var n = parseInt(String(v == null ? '' : v).split('.')[0], 10); return isNaN(n) ? '' : String(n); }
function parseDevice(ua, ch, w, h){
  ua = String(ua || ''); ch = ch || {};
  var os = '', br = '', m, i;
  var plat = String(ch.platform || ''), pv = majorOf(ch.platformVersion);
  var model = String(ch.model || '').trim();
  if (plat === 'Android' || /Android/.test(ua)) {
    var frozen = /Android 10; K[;)]/.test(ua);
    m = ua.match(/Android (\d+)/);
    var av = pv && pv !== '0' ? pv : (m && !frozen ? m[1] : '');
    os = 'Android' + (av ? ' ' + av : (frozen ? ' 10+' : ''));
    if (model && model !== 'K') os += ' (' + model.slice(0, 40) + ')';
  } else if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) {
    m = ua.match(/OS (\d+)[_.]/); os = 'iOS' + (m ? ' ' + m[1] : '');
  } else if (plat === 'Windows' || /Windows/.test(ua)) {
    // platformVersion: 0 = Win7/8/8.1，1~10 = Win10，>=13 = Win11
    var wv = pv === '' ? 0 : +pv;
    os = 'Windows' + (wv >= 13 ? ' 11' : wv >= 1 ? ' 10' : '');
  } else if (plat.toLowerCase() === 'macos' || /Mac OS X/.test(ua)) {
    os = 'MacOS' + (pv && pv !== '10' ? ' ' + pv : '');
  } else if (plat === 'Chrome OS' || /CrOS/.test(ua)) os = 'ChromeOS';
  else if (plat === 'Linux' || /Linux/.test(ua)) os = 'Linux';
  // 内嵌 WebView（微信 / QQ）优先，其次 UA-CH 品牌，最后回落到 UA 正则
  var INAPP = [['微信', /MicroMessenger\/(\d+)/], ['QQ', /QQ\/(\d+)/]];
  for (i = 0; i < INAPP.length && !br; i++) { if ((m = ua.match(INAPP[i][1]))) br = INAPP[i][0] + ' ' + m[1]; }
  var brands = ch.fullVersionList || ch.brands;
  if (!br && brands && brands.length) {
    var NAMES = { 'Google Chrome':'Chrome', 'Microsoft Edge':'Edge', 'Opera':'Opera', 'Samsung Internet':'Samsung', 'Brave':'Brave', 'Chromium':'Chromium' };
    var pick = null;
    for (i = 0; i < brands.length; i++) {
      var b = brands[i] || {};
      if (!b.brand || /not.?a.?brand/i.test(b.brand) || b.brand === 'Chromium') continue;
      pick = b; break;
    }
    if (!pick) for (i = 0; i < brands.length; i++) { if (brands[i] && brands[i].brand === 'Chromium') { pick = brands[i]; break; } }
    if (pick && majorOf(pick.version)) br = (NAMES[pick.brand] || pick.brand) + ' ' + majorOf(pick.version);
  }
  if (!br) {
    var B = [['Edge', /Edg\/(\d+)/], ['Firefox', /Firefox\/(\d+)/], ['Chrome', /Chrome\/(\d+)/], ['Safari', /Version\/(\d+).*Safari/]];
    for (i = 0; i < B.length; i++) { if ((m = ua.match(B[i][1]))) { br = B[i][0] + ' ' + m[1]; break; } }
  }
  var s = [os, br].filter(Boolean).join(' · ');
  return (s + (s ? ' · ' : '') + w + '×' + h).slice(0, 200);
}
var devCH = null;
function deviceText(){ return parseDevice(navigator.userAgent, devCH, screen.width, screen.height); }
$('devPrev').textContent = deviceText();
var devReady = (function(){
  var d = navigator.userAgentData;
  if (!d) return Promise.resolve();
  var base = { platform: d.platform, mobile: d.mobile, brands: d.brands };
  devCH = base; $('devPrev').textContent = deviceText();
  if (typeof d.getHighEntropyValues !== 'function') return Promise.resolve();
  return d.getHighEntropyValues(['platformVersion', 'model', 'fullVersionList']).then(function(v){
    devCH = Object.assign({}, base, v || {}); $('devPrev').textContent = deviceText();
  }).catch(function(){});
})();
function source(){
  try { if (document.referrer) { var u = new URL(document.referrer); if (/(^|\.)opencelst\.cv$/i.test(u.hostname)) return u.hostname; } } catch (e) {}
  return '';
}
function resetForm(){
  form.reset(); syncCat(); $('cnt').textContent = '0'; $('ferr').textContent = '';
  form.hidden = false; $('done').hidden = true; openedAt = Date.now();
  if (tsWidget !== null && window.turnstile) { try { window.turnstile.reset(tsWidget); } catch (e) {} tsToken = ''; }
}
function loadTurnstile(){
  if (!cfg.turnstile_enabled || !cfg.turnstile_site_key) return;
  window.__ocTs = function(){
    tsWidget = window.turnstile.render('#ts', { sitekey: cfg.turnstile_site_key, theme: document.documentElement.dataset.theme === 'light' ? 'light' : 'dark',
      callback: function(t){ tsToken = t; }, 'expired-callback': function(){ tsToken = ''; }, 'error-callback': function(){ tsToken = ''; } });
  };
  var s = document.createElement('script');
  s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=__ocTs';
  s.async = true; document.head.appendChild(s);
}
form.addEventListener('submit', async function(e){
  e.preventDefault();
  var err = $('ferr'); err.textContent = '';
  var title = $('title').value.trim(), body = $('body').value.trim();
  if (title.length < 4) { err.textContent = '标题至少 4 个字'; $('title').focus(); return; }
  if (body.length < 10) { err.textContent = '描述至少 10 个字'; $('body').focus(); return; }
  if (cfg.turnstile_enabled && !tsToken) { err.textContent = '请先完成人机验证'; return; }
  var btn = $('submit'); btn.disabled = true; btn.textContent = '提交中…';
  try {
    if ($('dev').checked) await Promise.race([devReady, new Promise(function(r){ setTimeout(r, 800); })]);
    var payload = {
      category: cat(), title: title, body: body, paper: cat() === 'paper' ? $('paper').value.trim() : '',
      nickname: $('nickname').value.trim(), contact: $('contact').value.trim(),
      include_device: $('dev').checked, device: $('dev').checked ? deviceText() : '', source: source(),
      website: $('website').value, elapsed_ms: Date.now() - openedAt, turnstile: tsToken
    };
    var j = await api('/api/community/feedback', { method:'POST', headers:{ 'Content-Type':'application/json' }, body: JSON.stringify(payload), cache:'no-store', timeout:30000 });
    saveTicket({ ticket:j.ticket, key:j.key, title:title, at:j.created_at || new Date().toISOString(), status:'received', statusAt:Date.now() });
    showDone(j.ticket, j.key);
  } catch (ex) {
    err.textContent = ex.message;
    if (tsWidget !== null && window.turnstile) { try { window.turnstile.reset(tsWidget); } catch (e2) {} tsToken = ''; }
  } finally { btn.disabled = false; btn.textContent = '提交反馈'; }
});
function showDone(t, k){
  form.hidden = true;
  var d = $('done'); d.hidden = false;
  d.innerHTML = '<div class="ok"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></div>' +
    '<h2>已收到，谢谢你！</h2><p>开发者会尽快查看。回复会显示在「我的反馈」里，只有你能看到。</p>' +
    '<div class="cred"><div><div class="k">工单号</div><div class="codebox"><code>' + esc(t) + '</code><button class="cp" type="button" data-cp="' + esc(t) + '">复制</button></div></div>' +
    '<div><div class="k">查看密钥</div><div class="codebox"><code>' + esc(k) + '</code><button class="cp" type="button" data-cp="' + esc(k) + '">复制</button></div></div>' +
    '<div><div class="k">专属链接（包含密钥，请勿分享给他人）</div><div class="codebox"><code>' + esc(shareLink(t, k)) + '</code><button class="cp" type="button" data-cp="' + esc(shareLink(t, k)) + '">复制</button></div></div></div>' +
    '<div class="warnbox">已自动保存在本浏览器。换设备或清除浏览器数据后，需要凭<b>工单号 + 查看密钥</b>才能找回，请截图或复制保存。密钥丢失后无法找回，如有紧急情况可凭工单号邮件联系 <a class="mail-link" href="mailto:support@opencelst.cv">support@opencelst.cv</a>。</div>' +
    '<div class="btns"><a class="btn btn-primary" href="#/t/' + esc(t) + '">查看这条反馈</a><a class="btn btn-ghost" href="#/new" id="again">再提交一条</a></div>';
  $('again').addEventListener('click', function(ev){ ev.preventDefault(); resetForm(); history.replaceState(history.state, '', '#/new'); });
  d.scrollIntoView({ block:'start', behavior: reduce ? 'auto' : 'smooth' });
}
document.addEventListener('click', function(e){
  var b = e.target.closest && e.target.closest('[data-cp]');
  if (!b) return;
  var lbl = b.querySelector('span') || b;
  var orig = b.dataset.cpLabel || '复制';
  copyText(b.dataset.cp).then(function(){
    lbl.textContent = '已复制';
    if (b.dataset.cpToast) toast('<span class="ck">✓</span><span>' + esc(b.dataset.cpToast) + '</span>');
    setTimeout(function(){ lbl.textContent = orig; }, 1500);
  }, function(){ toast('复制失败，请手动选择复制'); });
});

// ---------- confirm alert ----------
var alertEl = $('ocAlert'), alertTitle = $('ocAlertTitle'), alertMsg = $('ocAlertMsg');
var alertCancel = $('ocAlertCancel'), alertOk = $('ocAlertOk');
var alertState = null;
function closeConfirm(restoreFocus){
  if (!alertEl || alertEl.hidden) return;
  alertEl.hidden = true;
  var opener = alertState && alertState.opener;
  alertState = null;
  if (restoreFocus && opener && document.body.contains(opener)) {
    try { opener.focus({ preventScroll:true }); } catch (e) { opener.focus(); }
  }
}
function openConfirm(opts){
  opts = opts || {};
  if (!alertEl) return;
  alertTitle.textContent = opts.title || '';
  alertMsg.textContent = opts.msg || '';
  alertOk.textContent = opts.okLabel || '删除';
  alertState = { onOk: opts.onOk, opener: opts.opener || document.activeElement };
  alertEl.hidden = false;
  try { alertCancel.focus({ preventScroll:true }); } catch (e) { alertCancel.focus(); }
}
if (alertCancel) alertCancel.addEventListener('click', function(){ closeConfirm(true); });
if (alertOk) alertOk.addEventListener('click', function(){
  var fn = alertState && alertState.onOk;
  closeConfirm(false);
  if (typeof fn === 'function') fn();
});
if (alertEl) alertEl.addEventListener('click', function(e){
  if (e.target === alertEl) closeConfirm(true);
});
document.addEventListener('keydown', function(e){
  if (e.key === 'Escape' && alertEl && !alertEl.hidden) closeConfirm(true);
});

// ---------- mine ----------
var mineSyncSeq = 0, lastMineSync = 0;
function updateMineStatusPill(ticket, status){
  var nodes = document.querySelectorAll('#mineList [data-ticket-status]');
  for (var i = 0; i < nodes.length; i++) {
    if (nodes[i].getAttribute('data-ticket-status') === ticket) {
      var key = STATUS[status] ? status : 'received';
      var st = STATUS[key];
      nodes[i].className = 'pill status-pill ' + st[0];
      nodes[i].setAttribute('data-status', key);
      nodes[i].innerHTML = '<i></i>' + st[1];
    }
  }
}
function syncMineStatuses(force){
  var now = Date.now();
  var targets = loadTickets().filter(function(t){
    if (!t || !t.ticket || !t.key) return false;
    if (t.status === 'resolved' || t.status === 'not_planned') return false;
    if (!force && t.statusAt && now - t.statusAt < 30000) return false;
    return true;
  }).slice(0, 8);
  if (!targets.length) return;
  lastMineSync = now;
  var seq = ++mineSyncSeq;
  targets.forEach(function(t){
    api('/api/community/feedback/' + t.ticket, { headers:{ 'X-Feedback-Key': t.key }, cache:'no-store' }).then(function(j){
      if (seq !== mineSyncSeq || !findKey(t.ticket)) return;
      var st = resolveStatus(j.status, j.messages);
      saveTicket({ ticket:t.ticket, key:t.key, title:j.title, at:j.created_at, status:st, statusAt:Date.now() }, { keepOrder:true });
      if (!$('v-mine').hidden) updateMineStatusPill(t.ticket, st);
    }).catch(function(){});
  });
}
function renderMine(){
  var a = loadTickets(), ul = $('mineList'), cnt = $('mineCount'), clr = $('mineClear');
  if (cnt) {
    cnt.textContent = a.length ? ('共 ' + a.length + ' 条') : '';
    cnt.hidden = !a.length;
  }
  if (clr) clr.hidden = !a.length;
  if (!a.length) { ul.innerHTML = '<li class="empty" style="padding:16px 0">这台设备上还没有提交过反馈。</li>'; return; }
  ul.innerHTML = a.map(function(t){
    return '<li class="mine-item"><a href="#/t/' + esc(t.ticket) + '"><div class="t"><b>' + esc(t.title || t.ticket) + '</b><small>' + esc(t.ticket) + (t.at ? ' · ' + esc(fmtDate(t.at)) : '') + '</small></div><span class="mine-end">' + statusPillHtml(t.status || 'received', t.ticket) + '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></span></a><button class="mine-del" type="button" data-del="' + esc(t.ticket) + '" aria-label="删除本地记录 ' + esc(t.ticket) + '" title="从本设备删除"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3"/></svg></button></li>';
  }).join('');
  syncMineStatuses(false);
}
$('mineList').addEventListener('click', function(e){
  var btn = e.target && e.target.closest ? e.target.closest('[data-del]') : null;
  if (!btn) return;
  var ticket = btn.getAttribute('data-del') || '';
  var rec = loadTickets().filter(function(x){ return x && x.ticket === ticket; })[0];
  if (!rec) return;
  openConfirm({
    title: '删除这条本地记录？',
    msg: '仅从本设备列表移除「' + (rec.title || ticket) + '」（' + ticket + '），不会撤回已提交给开发者的反馈。若未另行保存查看密钥，删除后将无法再从此列表打开。',
    okLabel: '删除',
    opener: btn,
    onOk: function(){
      mineSyncSeq++;
      var res = removeTicket(ticket);
      if (curThread === ticket) { curThread = ''; curThreadKey = ''; }
      renderMine();
      if (res.removed) toast('<span class="ck">✓</span><span>已删除本地记录 ' + esc(ticket) + '</span>');
    }
  });
});
var mineClearBtn = $('mineClear');
if (mineClearBtn) mineClearBtn.addEventListener('click', function(){
  var n = loadTickets().length;
  if (!n) return;
  openConfirm({
    title: '清空全部本地记录？',
    msg: '将从本设备移除全部 ' + n + ' 条反馈记录，不会撤回已提交给开发者的反馈。若未另行保存工单号和查看密钥，清空后将无法找回。',
    okLabel: '全部清空',
    opener: mineClearBtn,
    onOk: function(){
      mineSyncSeq++;
      clearTickets();
      curThread = '';
      curThreadKey = '';
      renderMine();
      toast('<span class="ck">✓</span><span>已清空本设备反馈记录</span>');
    }
  });
});
$('lookup').addEventListener('submit', function(e){
  e.preventDefault();
  var t = $('lkT').value.trim().toUpperCase(), k = $('lkK').value.trim();
  if (!/^OC-[A-Z0-9]{8}$/.test(t)) { $('lkErr').textContent = '工单号格式应为 OC- 加 8 位字母数字'; return; }
  if (!k) { $('lkErr').textContent = '请输入查看密钥'; return; }
  $('lkErr').textContent = '';
  location.hash = '#/t/' + t + '/' + encodeURIComponent(k);
});

// ---------- thread (chat) ----------
var curThread = '', curThreadKey = '', lastAutoRefresh = 0;
var lastMsgCount = 0;
function autoSizeComposer(el){
  if (!el) return;
  el.style.height = '44px';
  var h = Math.min(Math.max(el.scrollHeight, 44), 120);
  el.style.height = h + 'px';
}
async function showThread(t, k, opts){
  opts = opts || {};
  var sameTicket = curThread === t;
  curThread = t;
  curThreadKey = k || '';
  var box = $('thread');
  if (!k) {
    box.innerHTML = '<div class="chat-state empty">这台设备上没有 ' + esc(t) + ' 的查看密钥。<br><a class="btn btn-ghost btn-sm" style="margin-top:12px" href="#/mine">输入密钥查看</a></div>';
    return;
  }
  var rb = $('refreshBtn');
  if (opts.keep) {
    if (rb) { rb.disabled = true; rb.textContent = '刷新中…'; }
  } else {
    lastMsgCount = 0;
    box.innerHTML = '<div class="chat-state"><span class="skel" style="width:50%"></span><span class="skel"></span><span class="skel" style="width:70%"></span></div>';
  }
  try {
    var forceFresh = opts.refresh !== false;
    var qs = forceFresh ? '?refresh=1' : '';
    var j = await api('/api/community/feedback/' + t + qs, { headers:{ 'X-Feedback-Key': k }, cache:'no-store' });
    if (curThread !== t) return;
    lastAutoRefresh = Date.now();
    var effectiveStatus = resolveStatus(j.status, j.messages);
    saveTicket({ ticket:t, key:k, title:j.title, at:j.created_at, status:effectiveStatus, statusAt:Date.now() }, { keepOrder:true });
    setThreadChrome(true, j.title || t);
    renderThread(j, k, { preserveState: !!opts.keep && sameTicket, forceScrollBottom: !opts.keep || !sameTicket });
    if (opts.toast) toast('<span class="ck">✓</span><span>已刷新</span>');
  } catch (e) {
    if (curThread !== t) return;
    if (opts.keep) {
      if (rb) { rb.disabled = false; rb.textContent = '刷新'; }
      if (!opts.silent) toast(esc(e.message));
    } else {
      box.innerHTML = '<div class="chat-state empty">' + esc(e.message) + '<br><a class="btn btn-ghost btn-sm" style="margin-top:12px" href="#/mine">返回</a></div>';
    }
  }
}
function renderThread(j, k, opts){
  opts = opts || {};
  var prevBody = $('chatBody');
  var prevScrollTop = prevBody ? prevBody.scrollTop : 0;
  var prevCount = lastMsgCount;
  var prevDraft = '';
  var prevInput = $('replyTx');
  if (opts.preserveState && prevInput) prevDraft = prevInput.value;
  var prevFocused = opts.preserveState && prevInput && document.activeElement === prevInput;

  var msgs = Array.isArray(j.messages) ? j.messages : [];
  var effectiveStatus = resolveStatus(j.status, msgs);
  var hasDevReply = msgs.some(function(m){ return m && m.role === 'maintainer'; });
  var isClosed = effectiveStatus === 'resolved' || effectiveStatus === 'not_planned';
  setThreadChrome(true, j.title || j.ticket);

  var html = '<div class="chat-head">' +
    '<div class="chat-head-left">' +
      '<a class="chat-back" href="#/mine" aria-label="返回我的反馈"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 6-6 6 6 6"/></svg></a>' +
      '<div class="chat-title-wrap"><h2>' + esc(j.title) + '</h2><small>' + esc(j.ticket) + ' · ' + esc(j.category_label) + ' · ' + esc(fmtDate(j.created_at)) + '</small></div>' +
    '</div>' +
    '<div class="th-meta">' + statusPillHtml(effectiveStatus) + '<button class="btn btn-ghost btn-sm th-refresh" type="button" id="refreshBtn" aria-label="刷新状态">刷新</button></div>' +
  '</div>' +
  '<div class="chat-body" id="chatBody" role="log" aria-live="polite" aria-label="对话记录">';

  msgs.forEach(function(m){
    var dev = m.role === 'maintainer';
    if (dev) {
      html += '<div class="chat-row in">' +
        '<div class="chat-av" aria-hidden="true"><span class="logo"></span></div>' +
        '<div class="chat-col">' +
          '<div class="chat-meta"><b>开发者</b><span class="tag">官方</span><time>' + esc(fmtDate(m.at)) + '</time></div>' +
          '<div class="bubble in">' + esc(m.text) + '</div>' +
        '</div>' +
      '</div>';
    } else {
      html += '<div class="chat-row out">' +
        '<div class="chat-col">' +
          '<div class="chat-meta"><time>' + esc(fmtDate(m.at)) + (m.pending ? ' · 同步中' : '') + '</time><b>我</b></div>' +
          '<div class="bubble out">' + esc(m.text) + '</div>' +
        '</div>' +
      '</div>';
    }
  });
  if (!isClosed && !hasDevReply) {
    html += '<div class="chat-sys">已收到你的反馈，开发者回复后会以消息形式显示在这里</div>';
  }
  html += '</div><div class="chat-foot">';
  if (!isClosed) {
    html += '<form class="chat-composer" id="replyForm" novalidate>' +
      '<textarea id="replyTx" class="chat-input" rows="1" maxlength="3000" aria-label="补充说明" placeholder="输入补充说明…"></textarea>' +
      '<button class="btn btn-primary chat-send" type="submit" id="rBtn">发送</button>' +
    '</form>' +
    '<div class="chat-foot-meta"><span class="ferr" id="rErr" role="alert"></span><span class="chat-privacy-hint">仅开发者可见</span></div>';
  } else {
    html += '<div class="chat-closed">这条反馈已关闭。如果问题还在，欢迎<a href="#/new">提交新的反馈</a>。</div>';
  }
  html += '</div>';

  $('thread').innerHTML = html;

  var body = $('chatBody');
  if (body) {
    if (opts.forceScrollBottom || msgs.length > prevCount || !opts.preserveState) {
      body.scrollTop = body.scrollHeight;
    } else {
      body.scrollTop = prevScrollTop;
    }
  }
  lastMsgCount = msgs.length;

  var rb = $('refreshBtn');
  if (rb) rb.addEventListener('click', function(){ showThread(j.ticket, k, { keep:true, refresh:true, toast:true }); });

  var rf = $('replyForm');
  var rTx = $('replyTx');
  if (rTx) {
    if (prevDraft) { rTx.value = prevDraft; autoSizeComposer(rTx); }
    if (prevFocused) { try { rTx.focus({ preventScroll:true }); } catch (e) { rTx.focus(); } }
    rTx.addEventListener('input', function(){ autoSizeComposer(rTx); if ($('rErr')) $('rErr').textContent = ''; });
    rTx.addEventListener('keydown', function(ev){
      if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
        ev.preventDefault();
        if (rf && typeof rf.requestSubmit === 'function') rf.requestSubmit();
        else if (rf) rf.dispatchEvent(new Event('submit', { cancelable:true }));
      }
    });
  }
  if (rf) rf.addEventListener('submit', async function(e){
    e.preventDefault();
    var tx = $('replyTx').value.trim();
    if (tx.length < 2) { $('rErr').textContent = '至少写 2 个字'; return; }
    var b = $('rBtn'); b.disabled = true; b.textContent = '发送中…';
    try {
      var r = await api('/api/community/feedback/' + j.ticket + '/reply', { method:'POST', headers:{ 'Content-Type':'application/json', 'X-Feedback-Key': k }, body: JSON.stringify({ text: tx }), cache:'no-store', timeout:30000 });
      saveTicket({ ticket:j.ticket, key:k, title:r.title || j.title, at:r.created_at || j.created_at, status:resolveStatus(r.status, r.messages), statusAt:Date.now() }, { keepOrder:true });
      renderThread(r, k, { preserveState:false, forceScrollBottom:true });
      toast('<span class="ck">✓</span><span>已发送</span>');
    } catch (ex) { $('rErr').textContent = ex.message; b.disabled = false; b.textContent = '发送'; }
  });
}
document.addEventListener('visibilitychange', function(){
  if (document.hidden) return;
  if (!$('v-thread').hidden && curThread && curThreadKey && Date.now() - lastAutoRefresh > 5000) {
    showThread(curThread, curThreadKey, { keep:true, refresh:true, silent:true });
  } else if (!$('v-mine').hidden && Date.now() - lastMineSync > 15000) {
    syncMineStatuses(false);
  }
});

// ---------- init ----------
syncCat();
route();
api('/api/community/config').then(function(c){
  cfg = c;
  if (c.feedback_enabled === false) { $('off').hidden = false; $('submit').disabled = true; }
  loadTurnstile();
}).catch(function(){});
"""


# ---------------------------------------------------------------------------
# license（MIT 许可证，与 GitHub 仓库 LICENSE 文件逐字一致）
# ---------------------------------------------------------------------------

LICENSE_CSS = r"""
.lic-stack{display:grid;gap:18px;max-width:860px;margin:10px auto 0}
.lic-summary{padding:24px}
.lic-sum-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;padding-bottom:18px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.lic-sum-head h2{font-size:21px;font-weight:700;letter-spacing:-.01em}
.lic-sum-head p{color:var(--muted);font-size:14px;margin-top:6px;max-width:600px;line-height:1.6}
.lic-cols{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;padding-top:18px}
.lic-col h3{font:600 12.5px var(--mono);letter-spacing:.04em;color:var(--muted);text-transform:uppercase;margin-bottom:10px}
.lic-col ul{list-style:none;display:grid;gap:8px;font-size:14px;color:var(--text)}
.lic-col li{display:flex;align-items:flex-start;gap:8px;line-height:1.45}
.lic-col li svg{width:16px;height:16px;flex:none;margin-top:2px;fill:none;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.lic-col li.ok svg{stroke:var(--g)}
.lic-col li.no svg{stroke:var(--r)}
.lic-col li.info svg{stroke:var(--cyan)}
.lic-col li small{display:block;font-size:12px;color:var(--dim);margin-top:1px}
.lic-note{margin-top:18px;padding-top:14px;border-top:1px solid var(--line);font-size:12.5px;color:var(--dim);line-height:1.55}
.lic-file{padding:0;overflow:hidden}
.lic-bar{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--surface);flex-wrap:wrap}
.lic-meta{display:flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap}
.lic-fname{display:inline-flex;align-items:center;gap:7px;font:600 13.5px var(--mono);color:var(--text)}
.lic-fname svg{width:15px;height:15px;stroke:var(--muted);fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.lic-stat{font:12px var(--mono);color:var(--dim)}
.lic-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.lic-actions .btn{height:32px;padding:0 12px;font-size:12.5px;border-radius:9px}
.lic-actions .btn svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.lic-pre{margin:0;padding:22px 24px;font:13.5px/1.75 var(--mono);color:var(--text);white-space:pre-wrap;word-break:break-word;overflow-x:auto;background:transparent}
@media (max-width:720px){
  .lic-summary{padding:18px}
  .lic-cols{grid-template-columns:1fr;gap:16px}
  .lic-bar{padding:12px 14px}
  .lic-actions{width:100%}
  .lic-actions .btn{flex:1 1 auto;justify-content:center}
  .lic-pre{padding:16px 14px;font-size:12.5px;line-height:1.7}
}
"""


def build_license_body(license_text: str) -> str:
    lines = len(license_text.splitlines())
    byte_len = len((license_text + "\n").encode("utf-8"))
    escaped = html.escape(license_text)
    check_svg = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>'
    x_svg = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>'
    info_svg = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>'
    return f"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">MIT License · SPDX: MIT</span>
      <h1><span class="grad">MIT 许可证</span></h1>
      <p class="lead">OpenCELST 采用 MIT 开源许可协议发布。以下摘要与完整原文均与 GitHub 仓库的 LICENSE 文件保持一致。</p>
    </section>

    <div class="lic-stack">
      <section class="card lic-summary" aria-label="许可证摘要">
        <div class="lic-sum-head">
          <div>
            <h2>MIT License</h2>
            <p>一种简短且宽松的开源许可证，仅要求在衍生作品中保留版权与许可声明。在许可的范围内，修改和分发后的代码可以使用不同条款，且无需公开源代码。</p>
          </div>
          <span class="pill ok"><i></i>SPDX: MIT</span>
        </div>
        <div class="lic-cols">
          <div class="lic-col">
            <h3>允许 · Permissions</h3>
            <ul>
              <li class="ok">{check_svg}<span>商业使用<small>Commercial use</small></span></li>
              <li class="ok">{check_svg}<span>修改<small>Modification</small></span></li>
              <li class="ok">{check_svg}<span>分发<small>Distribution</small></span></li>
              <li class="ok">{check_svg}<span>私人使用<small>Private use</small></span></li>
            </ul>
          </div>
          <div class="lic-col">
            <h3>限制 · Limitations</h3>
            <ul>
              <li class="no">{x_svg}<span>免责声明<small>Liability</small></span></li>
              <li class="no">{x_svg}<span>无担保<small>Warranty</small></span></li>
            </ul>
          </div>
          <div class="lic-col">
            <h3>条件 · Conditions</h3>
            <ul>
              <li class="info">{info_svg}<span>保留许可与版权声明<small>License and copyright notice</small></span></li>
            </ul>
          </div>
        </div>
        <p class="lic-note">以上摘要与 GitHub 许可证页一致，仅供参考，不构成法律建议；具体条款以完整原文为准。如有版权或授权相关咨询，请联系 <!--email_off--><a class="mail-link" href="mailto:support@opencelst.cv">support@opencelst.cv</a><!--/email_off-->。</p>
      </section>

      <section class="card lic-file" aria-label="LICENSE 原文">
        <div class="lic-bar">
          <div class="lic-meta">
            <span class="lic-fname"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h6"/></svg>LICENSE</span>
            <span class="lic-stat">{lines} lines · {byte_len} bytes</span>
            <span class="pill info"><i></i>与 GitHub main 分支一致</span>
          </div>
          <div class="lic-actions">
            <button class="btn btn-ghost" type="button" id="copyLic"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg><span>复制全文</span></button>
            <button class="btn btn-ghost" type="button" id="dlLic"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg><span>下载 LICENSE</span></button>
            <a class="btn btn-primary" href="https://github.com/Yuan0-o/OpenCELST/blob/main/LICENSE" target="_blank" rel="noopener"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3h7v7M10 14 21 3M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/></svg><span>GitHub 原文件</span></a>
          </div>
        </div>
        <pre class="lic-pre" id="licText">{escaped}</pre>
      </section>
    </div>
  </div>
</main>"""


LICENSE_JS = r"""
var licEl = $('licText');
var copyBtn = $('copyLic');
var dlBtn = $('dlLic');
if (copyBtn && licEl) {
  copyBtn.addEventListener('click', function(){
    var label = copyBtn.querySelector('span');
    copyText(licEl.textContent).then(function(){
      if (label) { label.textContent = '已复制'; setTimeout(function(){ label.textContent = '复制全文'; }, 1600); }
      toast('<span class="ck">✓</span><span>已复制 LICENSE 全文</span>');
    }, function(){
      toast('复制失败，请手动选择复制');
    });
  });
}
if (dlBtn && licEl) {
  dlBtn.addEventListener('click', function(){
    try {
      var blob = new Blob([licEl.textContent + '\n'], { type: 'text/plain;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'LICENSE';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function(){ URL.revokeObjectURL(url); }, 1000);
      toast('<span class="ck">✓</span><span>已开始下载 <span class="fn">LICENSE</span></span>');
    } catch (e) {
      toast('下载失败，请复制全文或前往 GitHub 下载');
    }
  });
}
"""


EXERCISE_CSS = r"""
html[data-theme=dark]{
  --ex-glass-thin:rgba(34,35,42,.74);
  --ex-glass-thin-hover:rgba(48,50,58,.86);
  --ex-input-bg:rgba(24,25,31,.84);
  --ex-glass-regular:rgba(22,23,28,.74);
  --ex-card-bg:#1e2026;
  --ex-card-hover-bg:#262830;
  --ex-border:rgba(255,255,255,.11);
  --ex-border-hover:rgba(255,255,255,.20);
  --ex-sheen:rgba(255,255,255,.09);
  --ex-shadow:0 14px 36px -22px rgba(0,0,0,.68);
  --ex-card-hover-shadow:0 12px 28px -12px rgba(0,0,0,.55);
  --ex-accent-bg:color-mix(in srgb,var(--blue) 18%,transparent);
  --ex-accent-border:color-mix(in srgb,var(--blue) 30%,transparent);
  --ex-accent-fg:color-mix(in srgb,var(--blue) 82%,#ffffff);
  --ex-modal-scrim:rgba(0,0,0,.58);
  --ex-modal-bg:rgba(28,28,32,.94);
  --ex-placeholder:rgba(235,235,245,.46);
}
html[data-theme=light]{
  --ex-glass-thin:rgba(255,255,255,.72);
  --ex-glass-thin-hover:rgba(255,255,255,.92);
  --ex-input-bg:rgba(255,255,255,.82);
  --ex-glass-regular:rgba(255,255,255,.66);
  --ex-card-bg:#ffffff;
  --ex-card-hover-bg:#ffffff;
  --ex-border:rgba(15,23,42,.09);
  --ex-border-hover:rgba(15,23,42,.18);
  --ex-sheen:rgba(255,255,255,.82);
  --ex-shadow:0 14px 34px -22px rgba(15,23,42,.16);
  --ex-card-hover-shadow:0 12px 26px -12px rgba(15,23,42,.16);
  --ex-accent-bg:color-mix(in srgb,var(--blue) 11%,transparent);
  --ex-accent-border:color-mix(in srgb,var(--blue) 20%,transparent);
  --ex-accent-fg:var(--blue);
  --ex-modal-scrim:rgba(15,23,42,.36);
  --ex-modal-bg:rgba(255,255,255,.94);
  --ex-placeholder:var(--dim);
}
.ex-hero{padding:92px 0 28px;text-align:center}
.ex-hero h1{font-size:clamp(28px,5vw,44px);font-weight:800;letter-spacing:-.03em;margin:10px 0 10px}
.ex-hero .lead{max-width:600px;margin:0 auto;color:var(--muted);font-size:15.5px;line-height:1.65}
.ex-controls{display:flex;flex-direction:column;gap:12px;align-items:center;margin:18px 0 26px}
.ex-pills{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;width:100%}
.ex-pill{min-height:38px;border:1px solid var(--ex-border);background:var(--ex-glass-thin);backdrop-filter:saturate(180%) blur(20px);-webkit-backdrop-filter:saturate(180%) blur(20px);box-shadow:inset 0 1px 0 var(--ex-sheen);color:var(--text);border-radius:999px;padding:8px 16px;font-size:13.5px;font-weight:600;cursor:pointer;transition:transform .16s ease,background .18s ease,border-color .18s ease,color .18s ease;-webkit-tap-highlight-color:transparent;outline:none}
.ex-pill:active{transform:scale(.96)}
.ex-pill.is-active{background:linear-gradient(180deg,rgba(255,255,255,.18) 0%,rgba(255,255,255,0) 48%),var(--blue);border-color:transparent;color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.32),0 8px 20px -6px var(--pri-shadow)}
.ex-search{width:100%;max-width:640px;margin:0 auto;position:relative}
.ex-search input{display:block;width:100%;height:44px;border-radius:999px;border:1px solid var(--ex-border);background:var(--ex-input-bg);backdrop-filter:saturate(180%) blur(20px);-webkit-backdrop-filter:saturate(180%) blur(20px);box-shadow:inset 0 1px 0 var(--ex-sheen);color:var(--text);padding:0 18px;font-size:14.5px;transition:border-color .18s ease,background .18s ease;-webkit-tap-highlight-color:transparent;outline:none;appearance:none;-webkit-appearance:none}
.ex-search input:focus{border-color:color-mix(in srgb,var(--blue) 60%,var(--ex-border));outline:none}
.ex-search input::placeholder{color:var(--ex-placeholder)}
.ex-group{margin-bottom:18px;border-radius:22px;border:1px solid var(--ex-border);background:var(--ex-glass-regular);backdrop-filter:saturate(180%) blur(26px);-webkit-backdrop-filter:saturate(180%) blur(26px);box-shadow:inset 0 1px 0 var(--ex-sheen),var(--ex-shadow);overflow:hidden}
.ex-group-head{width:100%;display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border:0;background:transparent;color:var(--text);font-size:16px;font-weight:700;cursor:pointer;text-align:left;-webkit-tap-highlight-color:transparent;outline:none}
.ex-group-head-left{display:flex;align-items:center;gap:10px}
.ex-count{font-size:12px;font-weight:600;padding:3px 10px;border-radius:999px;background:var(--ex-accent-bg);border:1px solid var(--ex-accent-border);color:var(--ex-accent-fg);font-variant-numeric:tabular-nums}
.ex-chev{display:inline-flex;color:var(--muted);transition:transform .22s ease;opacity:.85}
.ex-group.is-open .ex-chev{transform:rotate(180deg)}
.ex-group-body{display:none;padding:0 18px 18px}
.ex-group.is-open .ex-group-body{display:block}
.ex-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.ex-card{display:flex;flex-direction:column;justify-content:space-between;min-height:142px;padding:16px;border-radius:18px;border:1px solid var(--ex-border);background:var(--ex-card-bg);box-shadow:inset 0 1px 0 var(--ex-sheen);cursor:pointer;text-align:left;color:var(--text);transition:transform .16s ease,background .18s ease,border-color .18s ease,box-shadow .18s ease;-webkit-tap-highlight-color:transparent;outline:none}
.ex-card:active{transform:scale(.97)}
.ex-badges{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px}
.ex-tag{font-size:11.5px;font-weight:700;padding:3px 9px;border-radius:999px;background:var(--ex-accent-bg);border:1px solid var(--ex-accent-border);color:var(--ex-accent-fg);white-space:nowrap}
.ex-sec-tag{font-size:11.5px;font-weight:600;color:var(--muted);white-space:nowrap}
.ex-card-title{font-size:15.5px;font-weight:700;line-height:1.38;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin-bottom:10px}
.ex-card-foot{display:flex;align-items:center;justify-content:space-between;font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums;gap:8px}
.ex-dl-mini{font-weight:700;color:var(--ex-accent-fg);text-decoration:none}
.ex-empty{text-align:center;padding:56px 20px;color:var(--muted);font-size:15px}
.ex-pager{display:flex;flex-wrap:wrap;justify-content:center;align-items:center;gap:8px;margin:30px 0 18px}
.ex-pg-btn{min-width:38px;height:38px;padding:0 12px;border-radius:999px;border:1px solid var(--ex-border);background:var(--ex-glass-thin);box-shadow:inset 0 1px 0 var(--ex-sheen);color:var(--text);font-size:13.5px;font-weight:600;cursor:pointer;font-variant-numeric:tabular-nums;transition:transform .16s ease,background .18s ease,border-color .18s ease,color .18s ease;-webkit-tap-highlight-color:transparent;outline:none}
.ex-pg-btn.is-active{background:linear-gradient(180deg,rgba(255,255,255,.18) 0%,rgba(255,255,255,0) 48%),var(--blue);border-color:transparent;color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.32),0 8px 20px -6px var(--pri-shadow)}
.ex-pg-btn:disabled{opacity:.42;cursor:not-allowed}
html.ex-scroll-lock{overflow:hidden;overscroll-behavior:none}
body.ex-scroll-lock{position:fixed;left:0;right:0;width:100%;overflow:hidden;overscroll-behavior:none;touch-action:none}
.ex-modal-bg{position:fixed;inset:0;z-index:200;display:flex;align-items:center;justify-content:center;padding:20px;background:var(--ex-modal-scrim);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);overscroll-behavior:contain;touch-action:none}
.ex-modal-bg[hidden]{display:none}
.ex-modal{width:100%;max-width:460px;max-height:calc(100vh - 40px);max-height:calc(100dvh - 40px);overflow-y:auto;overscroll-behavior:contain;-webkit-overflow-scrolling:touch;touch-action:pan-y;border-radius:26px;border:1px solid var(--ex-border);background:var(--ex-modal-bg);backdrop-filter:saturate(180%) blur(32px);-webkit-backdrop-filter:saturate(180%) blur(32px);color:var(--text);padding:24px;box-shadow:inset 0 1px 0 var(--ex-sheen),0 24px 64px rgba(0,0,0,.42)}
.ex-modal h3{margin:0 0 12px;font-size:20px;font-weight:800;line-height:1.35;color:var(--text)}
.ex-meta-list{display:grid;grid-template-columns:86px 1fr;gap:8px 12px;font-size:13.5px;margin:14px 0 20px;line-height:1.5}
.ex-meta-k{color:var(--muted)}
.ex-meta-v{color:var(--text);font-weight:600;font-variant-numeric:tabular-nums;word-break:break-word}
.ex-modal-acts{display:flex;gap:10px;justify-content:flex-end}
.ex-modal-acts .btn-primary{background:linear-gradient(180deg,rgba(255,255,255,.18) 0%,rgba(255,255,255,0) 48%),var(--blue);color:#fff;border:none;box-shadow:inset 0 1px 0 rgba(255,255,255,.34),0 10px 24px -10px var(--pri-shadow)}
.ex-modal-acts .btn-ghost{background:var(--ex-glass-thin);border:1px solid var(--ex-border);color:var(--text)}
@media (hover:hover) and (pointer:fine){
  .ex-pill:not(.is-active):hover,.ex-pg-btn:not(.is-active):not(:disabled):hover{background:var(--ex-glass-thin-hover);border-color:var(--ex-border-hover)}
  .ex-card:hover{transform:translateY(-2px);background:var(--ex-card-hover-bg);border-color:var(--ex-border-hover);box-shadow:inset 0 1px 0 var(--ex-sheen),var(--ex-card-hover-shadow)}
}
@media (prefers-reduced-transparency: reduce){
  .ex-pill,.ex-search input,.ex-group,.ex-pg-btn,.ex-modal-bg,.ex-modal{backdrop-filter:none;-webkit-backdrop-filter:none}
  .ex-pill,.ex-search input,.ex-pg-btn{background:var(--ex-card-bg)}
  .ex-group,.ex-modal{background:var(--bg2)}
}
@media (prefers-reduced-motion: reduce){
  .ex-pill,.ex-card,.ex-chev,.ex-pg-btn{transition:none}
  .ex-pill:active,.ex-card:active,.ex-card:hover{transform:none}
}
"""

EXERCISE_BODY = r"""<main>
  <div class="wrap">
    <section class="ex-hero">
      <span class="eyebrow">Exercises</span>
      <h1><span class="grad">试题资源库</span></h1>
      <p class="lead">按日期归档每日新抓取与封装的听说试卷包，点击卡片查看详情并下载 .zip 文件导入 OpenCELST 练习。</p>
    </section>

    <div class="ex-controls">
      <div class="ex-pills" id="exFilterPills" role="tablist" aria-label="题型筛选">
        <button type="button" class="ex-pill is-active" role="tab" aria-selected="true" data-sec="all">全部</button>
        <button type="button" class="ex-pill" role="tab" aria-selected="false" data-sec="full">全真整卷</button>
        <button type="button" class="ex-pill" role="tab" aria-selected="false" data-sec="part_a">Part A</button>
        <button type="button" class="ex-pill" role="tab" aria-selected="false" data-sec="part_b">Part B</button>
        <button type="button" class="ex-pill" role="tab" aria-selected="false" data-sec="part_c">Part C</button>
      </div>
      <div class="ex-search">
        <input id="exSearchInput" type="search" placeholder="搜索试卷标题、主题或来源…" autocomplete="off">
      </div>
    </div>

    <div id="exGroupsContainer" aria-live="polite">
      <div class="ex-empty">正在加载试题资源…</div>
    </div>

    <nav class="ex-pager" id="exPagination" aria-label="分页导航"></nav>
  </div>

  <div class="ex-modal-bg" id="exModalBg" role="dialog" aria-modal="true" aria-labelledby="exModalTitle" hidden>
    <div class="ex-modal">
      <div class="ex-badges">
        <span class="ex-tag" id="exModalSource"></span>
        <span class="ex-sec-tag" id="exModalSection"></span>
      </div>
      <h3 id="exModalTitle"></h3>
      <p id="exModalSummary" style="color:var(--muted);font-size:14px;line-height:1.6;margin:0 0 12px"></p>
      <div class="ex-meta-list">
        <span class="ex-meta-k">制作日期</span><span class="ex-meta-v" id="exModalDate"></span>
        <span class="ex-meta-k">文件大小</span><span class="ex-meta-v" id="exModalSize"></span>
        <span class="ex-meta-k">存储方式</span><span class="ex-meta-v" id="exModalStorage"></span>
        <span class="ex-meta-k">文件名</span><span class="ex-meta-v allow-copy" id="exModalFilename"></span>
      </div>
      <div class="ex-modal-acts">
        <button type="button" class="btn btn-ghost" id="exModalClose">关闭</button>
        <a class="btn btn-primary" id="exModalDownload" href="#" download>下载试卷 (.zip)</a>
      </div>
    </div>
  </div>
</main>"""

EXERCISE_JS = r"""
var exState = { page: 1, pageSize: 24, section: 'all', q: '' };
var exTimer = null;
var exReqSeq = 0;
var exScrollLocked = false;
var exLockedScrollY = 0;
var exTouchStartY = 0;
var exModalBg = $('exModalBg');
var exModalEl = exModalBg ? exModalBg.querySelector('.ex-modal') : null;

function lockExScroll(){
  if (exScrollLocked) return;
  exLockedScrollY = window.scrollY || window.pageYOffset || document.documentElement.scrollTop || 0;
  var sbw = Math.max(0, window.innerWidth - document.documentElement.clientWidth);
  exScrollLocked = true;
  document.documentElement.classList.add('ex-scroll-lock');
  document.body.classList.add('ex-scroll-lock');
  document.body.style.top = (-exLockedScrollY) + 'px';
  if (sbw > 0) document.body.style.paddingRight = sbw + 'px';
}

function unlockExScroll(){
  if (!exScrollLocked) return;
  var restoreY = exLockedScrollY;
  exScrollLocked = false;
  document.documentElement.classList.remove('ex-scroll-lock');
  document.body.classList.remove('ex-scroll-lock');
  document.body.style.top = '';
  document.body.style.paddingRight = '';
  try { window.scrollTo({ top: restoreY, left: 0, behavior: 'instant' }); }
  catch (e) { window.scrollTo(0, restoreY); }
  if (typeof onScroll === 'function') onScroll();
}

function canModalScroll(deltaY){
  if (!exModalEl) return false;
  var maxScroll = exModalEl.scrollHeight - exModalEl.clientHeight;
  if (maxScroll <= 1) return false;
  if (deltaY < 0 && exModalEl.scrollTop <= 0) return false;
  if (deltaY > 0 && exModalEl.scrollTop >= maxScroll - 1) return false;
  return true;
}

function fmtSize(bytes){
  var b = Number(bytes || 0);
  if (!b || b <= 0) return '—';
  if (b < 1024) return b + ' B';
  if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
  return (b / (1024 * 1024)).toFixed(2) + ' MB';
}
function fmtDotDate(raw){
  var m = String(raw || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m ? (m[1] + '.' + m[2] + '.' + m[3]) : String(raw || '未知日期');
}
function openExModal(item){
  $('exModalSource').textContent = item.sourceLabel || '在线题库';
  $('exModalSection').textContent = item.sectionLabel || '全真整卷';
  $('exModalTitle').textContent = item.title || item.id;
  $('exModalSummary').textContent = item.summary || item.topic || '可直接导入 OpenCELST 客户端进行全真模考或专项练习。';
  $('exModalDate').textContent = '制作于 ' + fmtDotDate(item.date || item.createdAt);
  $('exModalSize').textContent = fmtSize(item.sizeBytes);
  $('exModalStorage').textContent = item.storage === 'r2' ? 'Cloudflare R2' : '高速节点';
  $('exModalFilename').textContent = item.filename || (item.id + '.zip');
  $('exModalDownload').href = API + (item.downloadUrl || ('/api/exercises/' + encodeURIComponent(item.id) + '/download'));
  if (exModalEl) exModalEl.scrollTop = 0;
  $('exModalBg').hidden = false;
  lockExScroll();
}
function closeExModal(){
  $('exModalBg').hidden = true;
  unlockExScroll();
}
$('exModalClose').addEventListener('click', closeExModal);
$('exModalBg').addEventListener('click', function(e){ if (e.target === $('exModalBg')) closeExModal(); });
if (exModalBg) {
  exModalBg.addEventListener('touchstart', function(e){
    if (e.touches && e.touches.length === 1) exTouchStartY = e.touches[0].clientY;
  }, { passive: true });
  exModalBg.addEventListener('touchmove', function(e){
    if (!exScrollLocked) return;
    var inModal = exModalEl && exModalEl.contains(e.target);
    if (!inModal) { e.preventDefault(); return; }
    if (!e.touches || e.touches.length !== 1) return;
    var curY = e.touches[0].clientY;
    var dy = exTouchStartY - curY;
    exTouchStartY = curY;
    if (!canModalScroll(dy)) e.preventDefault();
  }, { passive: false });
  exModalBg.addEventListener('wheel', function(e){
    if (!exScrollLocked) return;
    var inModal = exModalEl && exModalEl.contains(e.target);
    if (!inModal || !canModalScroll(e.deltaY)) e.preventDefault();
  }, { passive: false });
}
document.addEventListener('keydown', function(e){ if (e.key === 'Escape' && !$('exModalBg').hidden) closeExModal(); });

function renderPagination(page, totalPages){
  var nav = $('exPagination');
  nav.innerHTML = '';
  if (!totalPages || totalPages <= 1) return;
  function mkBtn(label, target, active, disabled){
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'ex-pg-btn' + (active ? ' is-active' : '');
    b.textContent = label;
    b.disabled = !!disabled;
    if (!disabled && !active) b.addEventListener('click', function(){ exState.page = target; loadExercises(); window.scrollTo({ top: 0, behavior: 'smooth' }); });
    return b;
  }
  nav.appendChild(mkBtn('‹', Math.max(1, page - 1), false, page <= 1));
  var pages = [];
  for (var i = 1; i <= totalPages; i++) {
    if (i === 1 || i === totalPages || Math.abs(i - page) <= 2) pages.push(i);
    else if (pages[pages.length - 1] !== '...') pages.push('...');
  }
  pages.forEach(function(p){
    if (p === '...') {
      var sp = document.createElement('span'); sp.textContent = '…'; sp.style.color = 'var(--dim)'; sp.style.padding = '0 4px'; nav.appendChild(sp);
    } else {
      nav.appendChild(mkBtn(String(p), p, p === page, false));
    }
  });
  nav.appendChild(mkBtn('›', Math.min(totalPages, page + 1), false, page >= totalPages));
}

function renderGroups(groups){
  var box = $('exGroupsContainer');
  box.innerHTML = '';
  if (!groups || !groups.length) {
    box.innerHTML = '<div class="ex-empty">暂时没有符合条件的试卷资源。</div>';
    return;
  }
  groups.forEach(function(grp, idx){
    var sec = document.createElement('section');
    sec.className = 'ex-group' + (idx < 3 ? ' is-open' : '');
    var head = document.createElement('button');
    head.type = 'button';
    head.className = 'ex-group-head';
    head.setAttribute('aria-expanded', idx < 3 ? 'true' : 'false');
    head.innerHTML = '<span class="ex-group-head-left"><span>' + esc(fmtDotDate(grp.date)) + '</span><span class="ex-count">' + esc(String(grp.count || grp.items.length)) + ' 套</span></span><span class="ex-chev">▾</span>';
    head.addEventListener('click', function(){
      var open = sec.classList.toggle('is-open');
      head.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    var body = document.createElement('div');
    body.className = 'ex-group-body';
    var grid = document.createElement('div');
    grid.className = 'ex-grid';
    (grp.items || []).forEach(function(item){
      var card = document.createElement('div');
      card.className = 'ex-card';
      card.setAttribute('role', 'button');
      card.tabIndex = 0;
      var dlHref = API + (item.downloadUrl || ('/api/exercises/' + encodeURIComponent(item.id) + '/download'));
      card.innerHTML =
        '<div>' +
          '<div class="ex-badges"><span class="ex-tag">' + esc(item.sourceLabel || '在线题库') + '</span><span class="ex-sec-tag">' + esc(item.sectionLabel || '全真整卷') + '</span></div>' +
          '<div class="ex-card-title">' + esc(item.title || item.id) + '</div>' +
        '</div>' +
        '<div class="ex-card-foot"><span>制作于 ' + esc(fmtDotDate(item.date || item.createdAt)) + '</span><span>' + esc(fmtSize(item.sizeBytes)) + '</span></div>';
      card.addEventListener('click', function(){ openExModal(item); });
      card.addEventListener('keydown', function(e){ if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openExModal(item); } });
      grid.appendChild(card);
    });
    body.appendChild(grid);
    sec.appendChild(head);
    sec.appendChild(body);
    box.appendChild(sec);
  });
}

function normExItemSection(raw){
  var s = String(raw || 'all').trim().toLowerCase();
  if (s === 'part_a' || s === 'part_b' || s === 'part_c') return s;
  return 'all';
}

function filterGroupsBySection(groups, sec){
  var list = groups || [];
  if (!sec || sec === 'all') return list;
  var target = (sec === 'full') ? 'all' : sec;
  var out = [];
  list.forEach(function(grp){
    var items = (grp && grp.items || []).filter(function(it){
      return normExItemSection(it && it.section) === target;
    });
    if (items.length) out.push({ date: grp.date, count: items.length, items: items });
  });
  return out;
}

async function loadExercises(){
  var box = $('exGroupsContainer');
  var pager = $('exPagination');
  var reqId = ++exReqSeq;
  var activeSec = exState.section;
  box.innerHTML = '<div class="ex-empty">正在加载试题资源…</div>';
  if (pager) pager.innerHTML = '';
  try {
    var qs = '?page=' + encodeURIComponent(exState.page) + '&page_size=' + encodeURIComponent(exState.pageSize) + '&section=' + encodeURIComponent(activeSec);
    if (exState.q) qs += '&q=' + encodeURIComponent(exState.q);
    var res = await api('/api/exercises' + qs, { cache: 'no-store' });
    if (reqId !== exReqSeq) return;
    renderGroups(filterGroupsBySection(res.groups || [], activeSec));
    renderPagination(res.page || 1, res.totalPages || 1);
  } catch (ex) {
    if (reqId !== exReqSeq) return;
    box.innerHTML = '<div class="ex-empty">' + esc(ex.message || '加载失败，请稍后重试') + '</div>';
    if (pager) pager.innerHTML = '';
  }
}

document.querySelectorAll('#exFilterPills .ex-pill').forEach(function(btn){
  btn.addEventListener('click', function(){
    document.querySelectorAll('#exFilterPills .ex-pill').forEach(function(x){
      x.classList.remove('is-active');
      x.setAttribute('aria-selected', 'false');
    });
    btn.classList.add('is-active');
    btn.setAttribute('aria-selected', 'true');
    exState.section = btn.getAttribute('data-sec') || 'all';
    exState.page = 1;
    loadExercises();
  });
});

$('exSearchInput').addEventListener('input', function(){
  clearTimeout(exTimer);
  var val = this.value.trim();
  exTimer = setTimeout(function(){ exState.q = val; exState.page = 1; loadExercises(); }, 280);
});

loadExercises();
"""


def main() -> int:
    src = SRC.read_text(encoding="utf-8")
    parts = extract(src)
    license_text = LICENSE_FILE.read_text(encoding="utf-8").strip()
    cl_csp = CSP_BASE.format(extra_script="", extra_connect="", frame="")
    is_csp = CSP_BASE.format(
        extra_script=" https://challenges.cloudflare.com",
        extra_connect=" https://challenges.cloudflare.com",
        frame="frame-src https://challenges.cloudflare.com; ",
    )
    lic_csp = (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "img-src data:; base-uri 'none'; form-action 'none'"
    )
    outputs = {
        LANDING / "changelog" / "index.html": page(
            parts,
            title="更新日志 · OpenCELST",
            desc="OpenCELST 广东高考英语听说模拟练习软件的更新日志：新功能、问题修复与体验优化。",
            url="https://opencelst.cv/changelog",
            pg="更新日志",
            csp=cl_csp,
            css=CHANGELOG_CSS,
            body=CHANGELOG_BODY,
            js=CHANGELOG_JS,
            current="更新日志",
        ),
        LANDING / "issue" / "index.html": page(
            parts,
            title="问题反馈 · OpenCELST",
            desc="问题反馈已整合至 OpenCELST 应用内，登录后即可提交与查看工单。",
            url="https://app.opencelst.cv/issue",
            pg="问题反馈",
            csp=cl_csp,
            css=AUTH_CSS,
            body=ISSUE_GATE_BODY,
            js=ISSUE_GATE_JS,
            current="",
        ),
        LANDING / "login" / "index.html": page(
            parts,
            title="登录 · OpenCELST",
            desc="登录 OpenCELST 账号，进入在线测评、同步成绩与提交反馈。",
            url="https://app.opencelst.cv/login",
            pg="登录",
            csp=is_csp,
            css=AUTH_CSS,
            body=LOGIN_BODY,
            js=LOGIN_JS,
            current="",
        ),
        LANDING / "signup" / "index.html": page(
            parts,
            title="注册 · OpenCELST",
            desc="注册 OpenCELST 账号，登录后使用在线测评、成绩同步与问题反馈。",
            url="https://app.opencelst.cv/signup",
            pg="注册",
            csp=is_csp,
            css=AUTH_CSS,
            body=SIGNUP_BODY,
            js=SIGNUP_JS,
            current="",
        ),
        LANDING / "license" / "index.html": page(
            parts,
            title="MIT 许可证 · OpenCELST",
            desc="OpenCELST 采用 MIT 开源许可证，页面内容与 GitHub 仓库 LICENSE 文件逐字一致。",
            url="https://opencelst.cv/license",
            pg="许可证",
            csp=lic_csp,
            css=LICENSE_CSS,
            body=build_license_body(license_text),
            js=LICENSE_JS,
            current="许可证",
        ),
        LANDING / "exercise" / "index.html": page(
            parts,
            title="试题资源 · OpenCELST",
            desc="按日期分类浏览并下载 OpenCELST 每日更新的听说试卷包（.zip）。",
            url="https://exercise.opencelst.cv",
            pg="试题资源",
            csp=cl_csp,
            css=EXERCISE_CSS,
            body=EXERCISE_BODY,
            js=EXERCISE_JS,
            current="试题资源",
        ),
    }
    for path, html in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        print(f"wrote {path.relative_to(LANDING)} ({len(html.encode()):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
