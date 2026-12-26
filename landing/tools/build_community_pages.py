#!/usr/bin/env python3
"""生成 issue.opencelst.cv / changelog.opencelst.cv 两个单文件静态页。

共享部分（favicon / logo 的 base64、防闪烁主题脚本、主题 token、顶栏、页脚、主题切换与返回官网逻辑）
全部**从 download.html 原样抽取**，保证与下载页像素级一致、不手打 base64。

用法：python3 landing/tools/build_community_pages.py
产物：landing/issue/index.html、landing/changelog/index.html
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

LANDING = Path(__file__).resolve().parent.parent
SRC = LANDING / "download.html"


def between(s: str, start: str, end: str, *, include_end: bool = True) -> str:
    i = s.index(start)
    j = s.index(end, i)
    return s[i : j + (len(end) if include_end else 0)]


def extract(src: str) -> dict:
    favicon = re.search(r'<link rel="icon"[^>]*>', src).group(0)
    head_script = re.search(r"<script>\(function\(\)\{var k='oc-theme'.*?</script>", src, re.S).group(0)
    css_base = between(src, "html[data-theme=dark]{", "/* hero */", include_end=False)
    css_foot = between(src, "footer{border-top", "footer nav a{padding:6px 4px}")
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
  .toast{right:16px;left:16px;bottom:calc(16px + env(safe-area-inset-bottom));max-width:none;justify-content:space-between}
}
@media (prefers-reduced-motion:reduce){.skel{animation:none}#themeBtn svg{transition:none}.toast{transition:opacity .2s;transform:none}}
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
    var r = await fetch(API + path, { method: opts.method || 'GET', headers: opts.headers || {}, body: opts.body, signal: ctl.signal, credentials: 'omit', cache: opts.cache || 'default' });
    var j = null; try { j = await r.json(); } catch (e) {}
    if (!r.ok || !j || j.ok === false) { var err = new Error((j && j.error) || ('服务暂时不可用（' + r.status + '）')); err.status = r.status; throw err; }
    return j;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('网络超时，请稍后再试');
    if (e instanceof TypeError) throw new Error('网络连接失败，请检查网络后重试');
    throw e;
  } finally { clearTimeout(tm); }
}
"""


def footer(current: str) -> str:
    links = [
        ("https://opencelst.cv", "官网", True),
        ("https://download.opencelst.cv", "下载", False),
        ("https://changelog.opencelst.cv", "更新日志", False),
        ("https://issue.opencelst.cv", "反馈", False),
    ]
    out = []
    for href, label, home in links:
        attrs = ' data-home-nav' if home else ''
        if label == current:
            attrs += ' class="cur" aria-current="page"'
        out.append(f'      <a href="{href}"{attrs}>{label}</a>')
    out.append('      <a href="https://github.com/Yuan0-o/OpenCELST" target="_blank" rel="noopener">GitHub</a>')
    return (
        "<footer>\n  <div class=\"wrap\">\n    <div>© <span id=\"yr\">2026</span> OpenCELST · MIT License</div>\n    <nav>\n"
        + "\n".join(out)
        + "\n    </nav>\n  </div>\n</footer>"
    )


def page(parts: dict, *, title: str, desc: str, url: str, pg: str, csp: str, css: str, body: str, js: str, current: str) -> str:
    header = parts["header"].replace('<span class="pg">下载</span>', f'<span class="pg">{pg}</span>')
    if f'<span class="pg">{pg}</span>' not in header:
        raise SystemExit("header page label replace failed")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta name="theme-color" content="#07090d" id="metaTheme">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url}">
<meta property="og:type" content="website">
{parts["favicon"]}
{parts["head_script"]}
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
.cl-tools .meta{font-size:13px;color:var(--dim)}
.sw{display:inline-flex;align-items:center;gap:8px;font-size:13px;color:var(--muted);cursor:pointer;user-select:none;min-height:36px}
.sw input{appearance:none;-webkit-appearance:none;width:34px;height:20px;border-radius:99px;background:var(--surface-2);border:1px solid var(--line2);position:relative;cursor:pointer;transition:background .2s}
.sw input::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:var(--muted);transition:transform .2s,background .2s}
.sw input:checked{background:var(--cyan);border-color:transparent}
.sw input:checked::after{transform:translateX(14px);background:#fff}
.tl{position:relative;max-width:760px;margin:0 auto;padding-left:30px}
.tl::before{content:"";position:absolute;left:7px;top:8px;bottom:8px;width:2px;border-radius:2px;background:linear-gradient(var(--line2),var(--line) 80%,transparent)}
.day{position:relative;margin-bottom:22px;scroll-margin-top:calc(var(--nav-h) + 16px)}
.day::before{content:"";position:absolute;left:-30px;top:22px;width:16px;height:16px;border-radius:50%;background:var(--bg);border:2px solid var(--line2);box-sizing:border-box}
.day.new::before{border:0;background:var(--grad);box-shadow:0 0 0 4px color-mix(in srgb,var(--cyan) 18%,transparent)}
.day-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.day-head h2{font-size:18px;font-weight:650}
.day-head h2 a{color:inherit}
.grp+.grp{margin-top:14px}
.grp h3{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--muted);letter-spacing:.04em;margin-bottom:6px}
.grp h3 .ic{width:22px;height:22px;border-radius:7px;display:grid;place-items:center;font-size:12px;background:var(--surface-2)}
.grp ul{list-style:none;display:grid;gap:6px}
.grp li{position:relative;padding-left:16px;font-size:15px;line-height:1.6}
.grp li::before{content:"";position:absolute;left:3px;top:.72em;width:5px;height:5px;border-radius:50%;background:var(--dim)}
.grp li .raw{display:none;font:12px var(--mono);color:var(--dim);margin-top:2px;word-break:break-word}
.show-raw .grp li .raw{display:block}
.more{display:flex;justify-content:center;margin-top:8px}
.err{text-align:center;padding:32px 0;color:var(--muted)}
.err .btn{margin-top:12px}
@media (max-width:720px){.tl{padding-left:24px}.tl::before{left:5px}.day::before{left:-24px;width:14px;height:14px;top:20px}.grp li{font-size:14.5px}}
"""

CHANGELOG_BODY = r"""<main>
  <div class="wrap">
    <section class="hero">
      <span class="eyebrow">Changelog</span>
      <h1><span class="grad">更新日志</span></h1>
      <p class="lead">OpenCELST 的每一次改进都记录在这里。</p>
      <div style="margin-top:22px"><a class="btn btn-primary" href="https://download.opencelst.cv"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12M7 10l5 5 5-5M5 21h14"/></svg>下载最新版</a></div>
    </section>
    <div class="notice" id="stale" hidden>暂时连不上数据源，下面显示的可能不是最新内容。</div>
    <div class="cl-tools">
      <span class="meta" id="meta">正在加载…</span>
      <label class="sw"><input type="checkbox" id="rawToggle">显示开发者原文</label>
    </div>
    <div class="card narrow" id="loading"><span class="skel" style="width:30%"></span><span class="skel"></span><span class="skel" style="width:80%"></span><span class="skel" style="width:60%"></span></div>
    <div class="tl" id="tl" aria-live="polite"></div>
    <div class="more"><button class="btn btn-ghost" id="moreBtn" type="button" hidden>加载更早的记录</button></div>
  </div>
</main>"""

CHANGELOG_JS = r"""
var ICON = { feature:'✨', fix:'🛠', improve:'⚡', papers:'📚' };
var tl = $('tl'), lastDate = '', loaded = 0;
function dateZh(d){ var p = d.split('-'); return p.length === 3 ? (p[0] + ' 年 ' + (+p[1]) + ' 月 ' + (+p[2]) + ' 日') : d; }
function renderDays(days){
  var html = '';
  days.forEach(function(d, i){
    var badge = d.released === false ? '<span class="pill wait"><i></i>即将发布</span>'
              : d.released === true ? '<span class="pill ok"><i></i>已包含在最新安装包</span>' : '';
    html += '<section class="day' + (loaded === 0 && i === 0 ? ' new' : '') + '" id="' + esc(d.date) + '">' +
      '<div class="day-head"><h2><a href="#' + esc(d.date) + '">' + esc(dateZh(d.date)) + '</a></h2>' + badge + '</div><div class="card">';
    d.groups.forEach(function(g){
      html += '<div class="grp"><h3><span class="ic" aria-hidden="true">' + (ICON[g.category] || '•') + '</span>' + esc(g.label) + '</h3><ul>';
      g.items.forEach(function(it){
        html += '<li>' + esc(it.text) + (it.source !== 'raw' ? '<div class="raw">' + esc((it.scopes && it.scopes.length ? '[' + it.scopes.join(',') + '] ' : '') + it.raw) + '</div>' : '') + '</li>';
      });
      html += '</ul></div>';
    });
    html += '</div></section>';
  });
  tl.insertAdjacentHTML('beforeend', html);
  loaded += days.length;
}
async function load(){
  var btn = $('moreBtn');
  btn.disabled = true;
  try {
    var j = await api('/api/community/changelog?days=20' + (lastDate ? '&before=' + encodeURIComponent(lastDate) : ''));
    $('loading').hidden = true;
    $('stale').hidden = !j.stale;
    if (!j.days.length && !loaded) { tl.innerHTML = '<div class="empty">还没有可展示的更新记录。</div>'; }
    renderDays(j.days);
    if (j.days.length) lastDate = j.days[j.days.length - 1].date;
    btn.hidden = !j.has_more;
    var meta = j.updated_at ? ('更新于 ' + fmtDate(j.updated_at)) : '';
    if (j.rewrite_pending) meta += (meta ? ' · ' : '') + j.rewrite_pending + ' 条正在整理成中文';
    $('meta').textContent = meta;
    if (loaded === j.days.length && location.hash.length > 1) {
      var el = document.getElementById(decodeURIComponent(location.hash.slice(1)));
      if (el) el.scrollIntoView({ block:'start', behavior: reduce ? 'auto' : 'smooth' });
    }
  } catch (e) {
    $('loading').hidden = true;
    if (!loaded) {
      tl.innerHTML = '<div class="err">加载失败：' + esc(e.message) + '<br><button class="btn btn-ghost btn-sm" type="button" id="retry">重试</button></div>';
      $('retry').addEventListener('click', function(){ tl.innerHTML = ''; $('loading').hidden = false; load(); });
      $('meta').textContent = '';
    } else { toast(esc(e.message)); }
  } finally { btn.disabled = false; }
}
$('moreBtn').addEventListener('click', load);
var rawT = $('rawToggle');
try { rawT.checked = localStorage.getItem('oc-cl-raw') === '1'; } catch (e) {}
function applyRaw(){ tl.classList.toggle('show-raw', rawT.checked); try { localStorage.setItem('oc-cl-raw', rawT.checked ? '1' : '0'); } catch (e) {} }
rawT.addEventListener('change', applyRaw); applyRaw();
load();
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
.chip input:focus-visible+span{outline:2px solid var(--cyan);outline-offset:2px}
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
.mine{list-style:none;display:grid;gap:10px}
.mine a{display:flex;align-items:center;gap:12px;padding:14px 16px;border:1px solid var(--line);border-radius:14px;background:var(--panel);transition:border-color .2s}
.mine .t{flex:1;min-width:0}
.mine .t b{display:block;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.mine .t small{font:12px var(--mono);color:var(--dim)}
.lookup{display:grid;grid-template-columns:1fr 1.4fr auto;gap:10px;align-items:end}
.sub{font-size:13px;font-weight:600;color:var(--muted);margin:26px 0 10px;letter-spacing:.04em}
.th-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}
.th-head h2{font-size:20px;line-height:1.35}
.th-head small{display:block;font:12.5px var(--mono);color:var(--dim);margin-top:4px}
.msgs{display:grid;gap:12px;margin-top:20px}
.msg{padding:12px 14px;border-radius:14px;border:1px solid var(--line);background:var(--surface);max-width:92%}
.msg.me{justify-self:end;background:var(--surface-2)}
.msg.dev{border-color:transparent;background:linear-gradient(var(--bg2),var(--bg2)) padding-box,var(--grad) border-box}
.msg .who{display:flex;gap:8px;align-items:center;font-size:12px;color:var(--dim);margin-bottom:4px}
.msg .who b{color:var(--text);font-weight:600}
.msg .tag{font:600 10.5px var(--mono);padding:1px 7px;border-radius:99px;background:var(--grad);color:#fff}
.msg .tx{white-space:pre-wrap;word-break:break-word;font-size:14.5px}
.reply{margin-top:20px}
@media (hover:hover) and (pointer:fine){.mine a:hover{border-color:var(--line2)}.tabs a:hover{color:var(--text)}.cp:hover{color:var(--text)}}
@media (max-width:720px){.f .row2,.lookup{grid-template-columns:1fr}.lookup .btn{width:100%}.f .actions .btn{width:100%;height:48px}.msg{max-width:100%}}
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
    <div class="notice" id="off" hidden>反馈功能暂时关闭，请稍后再来。</div>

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
            <label class="l" for="contact">联系方式<small>可选 · 邮箱或 QQ</small></label>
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
      <div class="card">
        <div class="sub" style="margin-top:0">本设备提交过的反馈</div>
        <ul class="mine" id="mineList"></ul>
        <div class="sub">用工单号查看</div>
        <form class="f lookup" id="lookup" novalidate>
          <div><label class="l" for="lkT">工单号</label><input type="text" id="lkT" placeholder="OC-XXXXXXXX" autocomplete="off" spellcheck="false"></div>
          <div><label class="l" for="lkK">查看密钥</label><input type="text" id="lkK" autocomplete="off" spellcheck="false"></div>
          <button class="btn btn-ghost" type="submit">查看</button>
        </form>
        <div class="ferr" id="lkErr" role="alert" style="margin-top:8px"></div>
      </div>
    </section>

    <!-- 详情 -->
    <section class="view narrow" id="v-thread" hidden>
      <div class="card" id="thread"></div>
    </section>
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
  received: ['info', '已收到'], open: ['wait', '处理中'], replied: ['ok', '开发者已回复'],
  resolved: ['ok', '已解决'], not_planned: ['mute', '暂不处理']
};
var cfg = { turnstile_enabled:false, turnstile_site_key:'', feedback_enabled:true };
var openedAt = Date.now(), tsWidget = null, tsToken = '';

function loadTickets(){ try { var a = JSON.parse(localStorage.getItem(STORE) || '[]'); return Array.isArray(a) ? a : []; } catch (e) { return []; } }
function saveTicket(t){
  var a = loadTickets().filter(function(x){ return x.ticket !== t.ticket; });
  a.unshift(t); try { localStorage.setItem(STORE, JSON.stringify(a.slice(0, 50))); } catch (e) {}
}
function findKey(ticket){ var x = loadTickets().filter(function(t){ return t.ticket === ticket; })[0]; return x ? x.key : ''; }
function shareLink(t, k){ return location.origin + location.pathname + '#/t/' + t + '/' + encodeURIComponent(k); }

// ---------- router ----------
function route(){
  var h = location.hash || '#/new', m;
  var view = 'new';
  if (h === '#/mine') view = 'mine';
  else if ((m = h.match(/^#\/t\/(OC-[A-Z0-9]{8})(?:\/(.+))?$/))) {
    view = 'thread';
    var key = m[2] ? decodeURIComponent(m[2]) : findKey(m[1]);
    if (m[2]) { saveTicket({ ticket:m[1], key:key, title: (loadTickets().filter(function(t){ return t.ticket === m[1]; })[0] || {}).title || '', at:'' }); history.replaceState(history.state, '', '#/t/' + m[1]); }
    showThread(m[1], key);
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
function deviceText(){
  var ua = navigator.userAgent, os = '', br = '', m;
  if ((m = ua.match(/Android (\d+)/))) os = 'Android ' + m[1];
  else if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) { m = ua.match(/OS (\d+)[_.]/); os = 'iOS' + (m ? ' ' + m[1] : ''); }
  else if (/Windows/.test(ua)) os = 'Windows'; else if (/Mac OS X/.test(ua)) os = 'macOS'; else if (/Linux/.test(ua)) os = 'Linux';
  var B = [['Edge', /Edg\/(\d+)/], ['微信', /MicroMessenger\/(\d+)/], ['QQ', /QQ\/(\d+)/], ['Firefox', /Firefox\/(\d+)/], ['Chrome', /Chrome\/(\d+)/], ['Safari', /Version\/(\d+).*Safari/]];
  for (var i = 0; i < B.length; i++) { if ((m = ua.match(B[i][1]))) { br = B[i][0] + ' ' + m[1]; break; } }
  var s = [os, br].filter(Boolean).join(' · ');
  return (s + (s ? ' · ' : '') + screen.width + '×' + screen.height).slice(0, 200);
}
$('devPrev').textContent = deviceText();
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
    var payload = {
      category: cat(), title: title, body: body, paper: cat() === 'paper' ? $('paper').value.trim() : '',
      nickname: $('nickname').value.trim(), contact: $('contact').value.trim(),
      include_device: $('dev').checked, device: $('dev').checked ? deviceText() : '', source: source(),
      website: $('website').value, elapsed_ms: Date.now() - openedAt, turnstile: tsToken
    };
    var j = await api('/api/community/feedback', { method:'POST', headers:{ 'Content-Type':'application/json' }, body: JSON.stringify(payload), cache:'no-store', timeout:30000 });
    saveTicket({ ticket:j.ticket, key:j.key, title:title, at:j.created_at || new Date().toISOString() });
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
    '<div class="warnbox">已自动保存在本浏览器。换设备或清除浏览器数据后，需要凭<b>工单号 + 查看密钥</b>才能找回，请截图或复制保存。密钥丢失后无法找回。</div>' +
    '<div class="btns"><a class="btn btn-primary" href="#/t/' + esc(t) + '">查看这条反馈</a><a class="btn btn-ghost" href="#/new" id="again">再提交一条</a></div>';
  $('again').addEventListener('click', function(ev){ ev.preventDefault(); resetForm(); history.replaceState(history.state, '', '#/new'); });
  d.scrollIntoView({ block:'start', behavior: reduce ? 'auto' : 'smooth' });
}
document.addEventListener('click', function(e){
  var b = e.target.closest && e.target.closest('[data-cp]');
  if (!b) return;
  copyText(b.dataset.cp).then(function(){ b.textContent = '已复制'; setTimeout(function(){ b.textContent = '复制'; }, 1500); }, function(){ toast('复制失败，请手动选择复制'); });
});

// ---------- mine ----------
function renderMine(){
  var a = loadTickets(), ul = $('mineList');
  if (!a.length) { ul.innerHTML = '<li class="empty" style="padding:16px 0">这台设备上还没有提交过反馈。</li>'; return; }
  ul.innerHTML = a.map(function(t){
    return '<li><a href="#/t/' + esc(t.ticket) + '"><div class="t"><b>' + esc(t.title || t.ticket) + '</b><small>' + esc(t.ticket) + (t.at ? ' · ' + esc(fmtDate(t.at)) : '') + '</small></div><span aria-hidden="true">›</span></a></li>';
  }).join('');
}
$('lookup').addEventListener('submit', function(e){
  e.preventDefault();
  var t = $('lkT').value.trim().toUpperCase(), k = $('lkK').value.trim();
  if (!/^OC-[A-Z0-9]{8}$/.test(t)) { $('lkErr').textContent = '工单号格式应为 OC- 加 8 位字母数字'; return; }
  if (!k) { $('lkErr').textContent = '请输入查看密钥'; return; }
  $('lkErr').textContent = '';
  location.hash = '#/t/' + t + '/' + encodeURIComponent(k);
});

// ---------- thread ----------
var curThread = '';
async function showThread(t, k){
  curThread = t;
  var box = $('thread');
  if (!k) {
    box.innerHTML = '<div class="empty">这台设备上没有 ' + esc(t) + ' 的查看密钥。<br><a class="btn btn-ghost btn-sm" style="margin-top:12px" href="#/mine">输入密钥查看</a></div>';
    return;
  }
  box.innerHTML = '<span class="skel" style="width:50%"></span><span class="skel"></span><span class="skel" style="width:70%"></span>';
  try {
    var j = await api('/api/community/feedback/' + t, { headers:{ 'X-Feedback-Key': k }, cache:'no-store' });
    if (curThread !== t) return;
    var x = loadTickets().filter(function(z){ return z.ticket === t; })[0];
    if (x && (!x.title || !x.at)) saveTicket({ ticket:t, key:k, title:j.title, at:j.created_at });
    renderThread(j, k);
  } catch (e) {
    if (curThread !== t) return;
    box.innerHTML = '<div class="empty">' + esc(e.message) + '<br><a class="btn btn-ghost btn-sm" style="margin-top:12px" href="#/mine">返回</a></div>';
  }
}
function renderThread(j, k){
  var st = STATUS[j.status] || STATUS.received;
  var html = '<div class="th-head"><div><h2>' + esc(j.title) + '</h2><small>' + esc(j.ticket) + ' · ' + esc(j.category_label) + ' · ' + esc(fmtDate(j.created_at)) + '</small></div>' +
    '<span class="pill ' + st[0] + '"><i></i>' + st[1] + '</span></div><div class="msgs">';
  j.messages.forEach(function(m){
    var dev = m.role === 'maintainer';
    html += '<div class="msg ' + (dev ? 'dev' : 'me') + '"><div class="who"><b>' + (dev ? '开发者' : '我') + '</b>' + (dev ? '<span class="tag">官方</span>' : '') +
      '<span>' + esc(fmtDate(m.at)) + (m.pending ? ' · 同步中' : '') + '</span></div><div class="tx">' + esc(m.text) + '</div></div>';
  });
  html += '</div>';
  if (j.status !== 'resolved' && j.status !== 'not_planned') {
    html += '<form class="f reply" id="replyForm" novalidate><div><label class="l" for="replyTx">补充说明</label><textarea id="replyTx" maxlength="3000" style="min-height:96px" placeholder="补充细节、回答开发者的问题…"></textarea></div>' +
      '<div class="ferr" id="rErr" role="alert"></div><div class="actions"><span class="hint">补充内容同样只有开发者能看到。</span><button class="btn btn-primary" type="submit" id="rBtn">发送</button></div></form>';
  } else {
    html += '<p class="hint" style="margin-top:18px;font-size:13px;color:var(--dim)">这条反馈已关闭。如果问题还在，欢迎<a href="#/new" style="color:var(--cyan)">提交新的反馈</a>。</p>';
  }
  $('thread').innerHTML = html;
  var rf = $('replyForm');
  if (rf) rf.addEventListener('submit', async function(e){
    e.preventDefault();
    var tx = $('replyTx').value.trim();
    if (tx.length < 2) { $('rErr').textContent = '至少写 2 个字'; return; }
    var b = $('rBtn'); b.disabled = true; b.textContent = '发送中…';
    try {
      var r = await api('/api/community/feedback/' + j.ticket + '/reply', { method:'POST', headers:{ 'Content-Type':'application/json', 'X-Feedback-Key': k }, body: JSON.stringify({ text: tx }), cache:'no-store', timeout:30000 });
      renderThread(r, k); toast('<span class="ck">✓</span> 已发送');
    } catch (ex) { $('rErr').textContent = ex.message; b.disabled = false; b.textContent = '发送'; }
  });
}

// ---------- init ----------
syncCat();
route();
api('/api/community/config').then(function(c){
  cfg = c;
  if (c.feedback_enabled === false) { $('off').hidden = false; $('submit').disabled = true; }
  loadTurnstile();
}).catch(function(){});
"""


def main() -> int:
    src = SRC.read_text(encoding="utf-8")
    parts = extract(src)
    cl_csp = CSP_BASE.format(extra_script="", extra_connect="", frame="")
    is_csp = CSP_BASE.format(
        extra_script=" https://challenges.cloudflare.com",
        extra_connect=" https://challenges.cloudflare.com",
        frame="frame-src https://challenges.cloudflare.com; ",
    )
    outputs = {
        LANDING / "changelog" / "index.html": page(
            parts,
            title="更新日志 · OpenCELST",
            desc="OpenCELST 广东高考英语听说模拟练习软件的更新日志：新功能、问题修复与体验优化。",
            url="https://changelog.opencelst.cv",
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
            desc="向 OpenCELST 开发者私密反馈 bug、题目错误或功能建议，仅开发者可见。",
            url="https://issue.opencelst.cv",
            pg="问题反馈",
            csp=is_csp,
            css=ISSUE_CSS,
            body=ISSUE_BODY,
            js=ISSUE_JS,
            current="反馈",
        ),
    }
    for path, html in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        print(f"wrote {path.relative_to(LANDING)} ({len(html.encode()):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
