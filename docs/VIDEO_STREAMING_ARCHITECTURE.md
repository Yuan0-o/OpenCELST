# OpenCELST 跨平台视频直连拉流架构方案

> **核心原则**：
> - **内置 48 套真题（2016–2026）**：Part A 720p 视频由 VPS 静态目录 `/var/www/opencelst-media` 经 Nginx `location ^~ /media/` 直接分发（主域名 `api.opencelst.cv`，备域名 `app.opencelst.cv`，使用 `provider: "direct_url"` + `backupUrls`），不经 Python 应用层代理。
> - **AI 生成模拟卷**：VPS 后端**零视频下载、零视频转码、零视频存储、零视频流量代理**。`server/part_a_video.py` 仅检索高清长视频素材直链，由全平台客户端（Web / Android / iOS / Windows / MacOS / Linux）直接从原平台 CDN 流式拉取播放，并统一支持**消音跟读**与**毫秒级字幕同步**。

---

## 1. 架构总览

```mermaid
flowchart LR
  subgraph Sources["数据源"]
    Real["48 套内置真题 (2016-2026)\nassets/papers/*.json\nVPS /media/papers/ 直链 (direct_url)"]
    AI["AI 生成模拟卷 (.zip)\nmanifest.json + media/partA/audio.mp3\nPexels/Pixabay/Coverr/Vimeo/Europeana 直链"]
    Bili["B站视频源 (扩展支持)\nsourceBvid / sourceCid"]
    YT["YouTube 视频源 (官方嵌入)\n11 位 videoId"]
  end

  subgraph Resolver["统一解析层 (VideoSourceResolver)"]
    VPS["VPS 无状态 JSON 解析\nGET /api/video/resolve\n(内存 TTL 缓存, 零视频字节)"]
    DirectAPI["客户端直连解析 (Native)\napi.bilibili.com/x/player/playurl"]
    Cache["客户端本地缓存 (ClientVideoCache)\nNative: 250MB LRU 文件缓存 + .part 原子写\nWeb: 内存 TTL 直链缓存 + 浏览器 HTTP 缓存"]
  end

  subgraph Player["统一播放器接口 (PartAVideoPlayer)"]
    Single["singleStream 管线\nmedia_kit + httpHeaders + 时间窗切片\n(VPS 直链 / B站 / 本地字节)"]
    Playlist["clipPlaylist 管线\n静音高清长视频流\n+ BoostedAudioPlayer / Stopwatch 主时钟"]
    YTEmbed["youtubeEmbed 管线\nyoutube-nocookie.com IFrame API\npostMessage 双向控制"]
    VimeoEmbed["vimeoEmbed 管线\nplayer.vimeo.com 官方嵌入\n无本地字节缓存"]
  end

  Real --> Cache
  AI --> Cache
  Bili --> DirectAPI
  Bili --> VPS
  DirectAPI --> Cache
  VPS --> Cache
  YT --> YTEmbed
  AI --> VimeoEmbed
  Cache --> Single
  Cache --> Playlist
  Single --> Overlay["统一叠加层\n消音跟读徽章 + 毫秒级 SubtitleCue 字幕"]
  Playlist --> Overlay
  YTEmbed --> Overlay
  VimeoEmbed --> Overlay
```

---

## 2. 各平台视频源方案

### 2.1 内置 48 套真题视频分发（VPS 静态 `/media/` 直链）

- **索引与配置**：48 套内置真题（2016–2026）由 `assets/papers/*.json` 与 `assets/papers/index.json` 统一管理（按最新年份倒序排列）。
- **静态直链分发**：Part A 720p MP4 视频部署于 VPS `/var/www/opencelst-media`，通过 Nginx `location ^~ /media/` 直接提供访问，主域名为 `https://api.opencelst.cv/media/papers/<id>/partA.mp4`，并在 `videoSource.backupUrls` 中配置备域名 `https://app.opencelst.cv/media/papers/<id>/partA.mp4`。
- **字幕与时间窗**：真题视频自带官方机考画面与内嵌字幕（`burnedInSubtitles: true`），并在 `videoTimeline` 与 `videoSource.window` 中记录精确毫秒区间：
  - **听原音（`aListen`）**：`listenStartMs` 至 `listenEndMs`，`muted: false`。
  - **消音跟读（`aRecord`）**：`recordStartMs` 至 `recordEndMs`，`muted: true`。

---

### 2.2 AI 生成卷高清完整视频素材源（Vimeo / Europeana / Coverr 主力轮询，备选 Pexels / Pixabay / Wikimedia）

- **完整视频优先 + 三源均衡轮询（零静态图片拼接）**：
  - `server/part_a_video.py` 不执行任何视频/图片字节下载，也不做 `ffmpeg` 视频拼接；仅调用各平台视频搜索 API 提取**横屏高清（>= 1280×720，优先 1080p）完整视频（目标 >= 60s，上限 600s）**直链元数据（`url`、`fallbackUrl`、`posterUrl`、`durationSec`、`width`、`height`、`kind: "video"`）。
  - AI 生卷主力轮询池包含 **`Vimeo`、`Europeana`、`Coverr`**（当未显式指定 `PARTA_VIDEO_PROVIDER_ORDER` 且已配置 Vimeo 或 Europeana 时，默认开启 `PARTA_VIDEO_PROVIDER_ROTATION=1` 在三者间轮询均衡使用，故障自动切换）；主力池均无可用视频时降级至 `Pexels -> Pixabay -> Wikimedia Commons`（全部 5 家 API 均支持多 Key/Token 轮换与限流/失败自动冷却切换，Vimeo 同时支持 `Retry-After` 与 `X-RateLimit-Reset`）。对于仅含 `public` 只读权限的 Vimeo Token，若 API 未返回 `files` / `play.progressive` 直链，自动回退为合规 `kind: "vimeo_embed"`（`https://player.vimeo.com/video/{id}?...` + `posterUrl`），由客户端 `VimeoEmbedView` 嵌入播放且绝不写入本地视频缓存。`Coverr` 自动过滤缩略图 URL 并优先排除 `still shot` 静帧描述。若当前源仅检索到较短片段，则挑选最少数量的高清视频无缝覆盖约 60s 时长（严格连续无 1ms 缝隙）。
  - Coverr 下载统计（`PATCH /videos/{id}/stats/downloads`）仅对最终选中的素材轻量上报。
  - `server/app.py` 仅合成纯音频 `media/partA/audio.mp3`（`edge-tts` + `loudnorm` + 可选钢琴 BGM），并将 `partA.videoSource`（`mode: "clip_playlist"`）写入 `manifest.json`。
  - 服务端不提供视频文件代理下载，`GET /videos/{filename}` 返回 `HTTP 410 Gone`。
- **客户端 `clipPlaylist` 同步机制**：
  - **画面层**：全平台（Web 与 Native）均优先播放 **HD 主流地址**（失败时自动回退至 `fallbackUrl`），`media_kit` 恒定静音（`volume = 0.0`）+ `PlaylistMode.single` 播放当前时间槽对应的视频直链。
  - **音频与主时钟层**：
    - 听原音（`muted == false`）：由 `BoostedAudioPlayer` 播放 `.zip` 内置的 `media/partA/audio.mp3`，驱动画面片段切换与 `SubtitleCue` 字幕同步。
    - 消音跟读（`muted == true`）：完全静音，由高精度 `Stopwatch` + 50ms 定时器作为主时钟，严格按毫秒同步画面切换与 `SubtitleCue` 字幕。
- **Token 时效说明**：Coverr 生产档直链带 `?token=`（一般至少 24 小时有效），若直链过期，可通过 `GET /api/video/resolve?provider=pexels&query=...&min_duration=45` 重新获取。

---

### 2.3 B站直连解析源（`provider: "bilibili"`）

#### 解析接口与参数
请求 `GET https://api.bilibili.com/x/player/playurl?bvid=<bvid>&cid=<cid>&qn=64&fnval=1&platform=html5&high_quality=1`（请求头附带 `User-Agent` 与 `Referer: https://www.bilibili.com/`）：

- 返回单一 **720P H.264 + AAC MP4** 直链（`durl[0].url`）。
- 备用签名端点 `/x/player/wbi/playurl` 同样可用；当基础端点返回风控/非 0 码时，自动拉取 `/x/web-interface/nav` 计算 WBI 签名（`wts` + `w_rid`）作为兜底。

#### 关键 CORS / Referer 行为矩阵

| 请求目标 | 请求头组合 | 结果 |
| --- | --- | --- |
| `api.bilibili.com/x/player/playurl` | 带外部 `Origin: https://opencelst.cv` | **HTTP 403 Forbidden**（拒绝跨域直调 API） |
| `bilivideo.com` / `akamaized.net` CDN | **不带 `Referer`**（即使带 `Origin: https://opencelst.cv`） | **HTTP 206 Partial Content**，`Access-Control-Allow-Origin: *` 或反射请求 `Origin` |
| `bilivideo.com` / `akamaized.net` CDN | 带外部 `Referer: https://opencelst.cv/` | **HTTP 403 Forbidden**（防盗链拒绝第三方 Referer） |
| `bilivideo.com` / `akamaized.net` CDN | 带 `Referer: https://www.bilibili.com/` | **HTTP 206 Partial Content**，`Access-Control-Allow-Origin: *` |

#### 接入策略
1. **Web 端（零视频代理）**：
   - 在 `web/index.html` 的 `<head>` 中注入 `<meta name="referrer" content="no-referrer">`（并在运行时由 `ensureNoReferrerMeta()` 幂等保证）。
   - 前端先调用 VPS 的无状态 JSON 接口 `GET /api/video/resolve?provider=bilibili&bvid=...&cid=...` 获取 `durl` 直链（仅 ~1 KB JSON）。
   - 浏览器 `<video>` 直接向 B站 CDN 发起不带 `Referer` 的 HTTP Range (`206`) 流式请求，**零视频字节经过 VPS**。
2. **Native 端（Android / iOS / Windows / MacOS / Linux）**：
   - 客户端直接请求 `api.bilibili.com/x/player/playurl`（获得离用户最近的国内 CDN 节点），仅在解析失败时回退到 VPS JSON 接口。
   - `media_kit` 通过 `Media(uri, httpHeaders: {'Referer': 'https://www.bilibili.com/', 'User-Agent': ...})` 直连拉流。
   - 同时异步触发 `ClientVideoCache.cacheRemoteStream()` 后台预缓存至本地 250 MB LRU 目录，确保从“听原音”切换至“消音跟读”时 0ms 瞬时跳转且不受直链 `deadline` 过期影响。
3. **为何不以 `player.bilibili.com/player.html` iframe 作为主力**：
   - 官方外链 iframe **不提供公开的 `postMessage` 控制 API**，无法在考中动态执行 `mute()`、`seekTo(recordStartSec)` 或监听 `currentTime` 触发字幕与自动交卷。
   - 因此仅将 `embedUrl` 作为元数据字段保留作人工降级参考，不用于自动机考主链路。

---

### 2.4 YouTube（官方嵌入源）

- **合规边界**：严格遵守 YouTube 服务条款（ToS），**禁止**在服务端或客户端提取/落盘缓存原始视频流。
- **接入方式**：使用官方无 Cookie 嵌入域：
  `https://www.youtube-nocookie.com/embed/{videoId}?enablejsapi=1&controls=0&modestbranding=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3`
- **Web 端控制**：`YoutubeEmbedView` 通过 `dart:ui_web` + `HTMLIFrameElement` 渲染，利用 `window.postMessage` 向 YouTube IFrame Player API 发送 `mute` / `unMute` / `setVolume` / `seekTo` / `playVideo` / `pauseVideo` 指令，并监听 `infoDelivery`（`currentTime` / `playerState`）配合 100ms 本地插值定时器驱动毫秒字幕与 `clipEndMs` 自动结束。
- **Native 端兜底**：不引入额外重型 WebView 原生插件，通过统一接口展示嵌入提示与同步字幕时钟，保证全原生端 CI 零构建风险。

---

## 3. 统一数据契约（`PartAVideoSource`）

```json
{
  "provider": "direct_url | bilibili | youtube | pexels | pixabay | coverr | vimeo | europeana | wikimedia | stock_playlist",
  "mode": "single_stream | clip_playlist | youtube_embed | vimeo_embed",
  "hasAudioTrack": true,
  "bvid": null,
  "cid": null,
  "page": 1,
  "youtubeId": null,
  "url": "https://api.opencelst.cv/media/papers/2026-A/partA.mp4",
  "backupUrls": [
    "https://app.opencelst.cv/media/papers/2026-A/partA.mp4"
  ],
  "embedUrl": null,
  "durationMs": 137200,
  "cacheKey": "vps_720p_2026-A_partA",
  "window": {
    "listenStartMs": 0,
    "listenEndMs": 68580,
    "recordStartMs": 68580,
    "recordEndMs": 137200
  },
  "clips": [
    {
      "url": "https://storage.coverr.co/s/...",
      "fallbackUrl": "https://storage.coverr.co/p/...",
      "posterUrl": "https://...",
      "kind": "video",
      "startMs": 0,
      "endMs": 60000,
      "provider": "pexels",
      "assetId": "abc123",
      "title": "morning park",
      "durationSec": 62.0,
      "width": 1920,
      "height": 1080
    }
  ]
}
```

当试卷通过 `media/partA/video.mp4`、`videoUrl` 或 `sourceBvid` 提供 Part A 视频时，`CelstPaper.effectivePartAVideoSource` 会统一归一化为 `PartAVideoSource` 对象。

---

## 4. 客户端缓存策略对比

| 平台 | 直链元数据缓存 | 视频字节缓存 | 关键机制 |
| --- | --- | --- | --- |
| **Native 端（Android / iOS / Windows / MacOS / Linux）** | 内存 TTL（按 `expiresAt - 5min` 过期） | `tempDir/opencelst_video_cache`（上限 **250 MB** LRU） | 并发去重、`.part` 下载后原子重命名、后台预缓存、YouTube 显式跳过 |
| **Web (浏览器)** | 内存 TTL（按 `expiresAt - 5min` 过期） | 浏览器原生 HTTP Range Cache | 不使用 IndexedDB 囤积大视频、`<meta name="referrer" content="no-referrer">` 保证外站 CDN 206 |
| **VPS 后端** | 内存 TTL（15 分钟，最多 500 条） | **严禁代理/缓存外站视频流** | 仅返回 JSON 解析结果，`GET /videos/{filename}` 返回 `410 Gone`；内置真题由 Nginx 静态目录直出 |
