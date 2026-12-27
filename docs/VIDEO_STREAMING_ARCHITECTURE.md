# OpenCELST 跨平台视频直连拉流架构方案

> **核心原则**：VPS（1C1G）**零视频下载、零视频转码、零视频存储、零视频流量代理**。所有真题与 AI 模拟卷的视频内容均由客户端（Web / Android / Windows）直接从 B站、YouTube、Coverr 等原平台 CDN 流式拉取播放，并统一兼容**消音跟读**与**毫秒级字幕同步**。

---

## 1. 架构总览

```mermaid
flowchart LR
  subgraph Sources["数据源"]
    Bili["40 套高考真题 (2016-2025)\ntools/import_real_papers.py + papers/index.json\nB站 sourceBvid / sourceCid / videoSource"]
    AI["AI 生成模拟卷 (.zip)\nmanifest.json + audio/partA.mp3\nCoverr/Pixabay/Wikimedia 直链"]
    YT["YouTube 视频源 (扩展兼容)\n11 位 videoId"]
  end

  subgraph Resolver["统一解析层 (VideoSourceResolver)"]
    VPS["VPS 无状态 JSON 解析\nGET /api/video/resolve\n(内存 TTL 缓存, 零视频字节)"]
    DirectAPI["客户端直连解析 (Native)\napi.bilibili.com/x/player/playurl"]
    Cache["客户端本地缓存 (ClientVideoCache)\nNative: 250MB LRU 文件缓存 + .part 原子写\nWeb: 内存 TTL 直链缓存 + 浏览器 HTTP 缓存"]
  end

  subgraph Player["统一播放器接口 (PartAVideoPlayer)"]
    Single["singleStream 管线\nmedia_kit + httpHeaders + 时间窗切片\n(B站真题 / 直链 MP4 / 本地字节)"]
    Playlist["clipPlaylist 管线\n静音空镜流循环 + Ken Burns 图片\n+ BoostedAudioPlayer / Stopwatch 主时钟"]
    YTEmbed["youtubeEmbed 管线\nyoutube-nocookie.com IFrame API\npostMessage 双向控制"]
  end

  Bili --> DirectAPI
  Bili --> VPS
  DirectAPI --> Cache
  VPS --> Cache
  AI --> Cache
  YT --> YTEmbed
  Cache --> Single
  Cache --> Playlist
  Single --> Overlay["统一叠加层\n消音跟读徽章 + 毫秒级 SubtitleCue 字幕"]
  Playlist --> Overlay
  YTEmbed --> Overlay
```

---

## 2. 各平台调研与实测结论

### 2.1 B站（Part A 40 套广东高考真题主力视频源）

#### 实测接口与返回值（2026-12-26 实测）
对 `2025-A`（`bvid=BV1MS4y1673R`，`cid=32035898100`）发起实测：

```
GET https://api.bilibili.com/x/player/playurl
    ?bvid=BV1MS4y1673R&cid=32035898100&qn=64&fnval=1&platform=html5&high_quality=1
Headers:
  User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36
  Referer: https://www.bilibili.com/
```

实测结果：
- 返回单一 **720P H.264 + AAC MP4** 直链（`durl[0].url`），文件大小约 `12.39 MB`，时长 `285.77s`，自带官方机考画面与内嵌字幕（`burnedInSubtitles: true`）。
- 备用签名端点 `/x/player/wbi/playurl` 同样可用；当基础端点返回风控/非 0 码时，自动拉取 `/x/web-interface/nav` 计算 WBI 签名（`wts` + `w_rid`）作为兜底。

#### 关键 CORS / Referer 实测矩阵

| 请求目标 | 请求头组合 | 实测结果 |
| --- | --- | --- |
| `api.bilibili.com/x/player/playurl` | 带外部 `Origin: https://opencelst.cv` | **HTTP 403 Forbidden**（拒绝跨域直调 API） |
| `bilivideo.com` / `akamaized.net` CDN | **不带 `Referer`**（即使带 `Origin: https://opencelst.cv`） | **HTTP 206 Partial Content**，`Access-Control-Allow-Origin: *` 或反射请求 `Origin` |
| `bilivideo.com` / `akamaized.net` CDN | 带外部 `Referer: https://opencelst.cv/` | **HTTP 403 Forbidden**（防盗链拒绝第三方 Referer） |
| `bilivideo.com` / `akamaized.net` CDN | 带 `Referer: https://www.bilibili.com/` | **HTTP 206 Partial Content**，`Access-Control-Allow-Origin: *` |

#### 由此确定的最佳实践
1. **Web 端（零视频代理）**：
   - 在 `web/index.html` 的 `<head>` 中注入 `<meta name="referrer" content="no-referrer">`（并在运行时由 `ensureNoReferrerMeta()` 幂等保证）。
   - 前端先调用 VPS 的无状态 JSON 接口 `GET /api/video/resolve?provider=bilibili&bvid=...&cid=...` 获取 `durl` 直链（仅 ~1 KB JSON）。
   - 浏览器 `<video>` 直接向 B站 CDN 发起不带 `Referer` 的 HTTP Range (`206`) 流式请求，**零视频字节经过 VPS**。
2. **Native 端（Android / Windows）**：
   - 客户端直接请求 `api.bilibili.com/x/player/playurl`（获得离用户最近的国内 CDN 节点），仅在解析失败时回退到 VPS JSON 接口。
   - `media_kit` 通过 `Media(uri, httpHeaders: {'Referer': 'https://www.bilibili.com/', 'User-Agent': ...})` 直连拉流。
   - 同时异步触发 `ClientVideoCache.cacheRemoteStream()` 后台预缓存至本地 250 MB LRU 目录，确保从“听原音”切换至“消音跟读”时 0ms 瞬时跳转且不受直链 `deadline` 过期影响。
3. **为何不以 `player.bilibili.com/player.html` iframe 作为主力**：
   - 官方外链 iframe **不提供公开的 `postMessage` 控制 API**，无法在考中动态执行 `mute()`、`seekTo(recordStartSec)` 或监听 `currentTime` 触发字幕与自动交卷。
   - 因此仅将 `embedUrl` 作为元数据字段保留作最终人工降级参考，不用于自动机考主链路。

#### 真题时间窗切片策略
40 套内置真题（由 `tools/import_real_papers.py` + `papers/index.json` 统一管理）在 `celst/data/papers.json` 中均包含精确的 `partA.timeline`（`duration`、`prepStartSec`、`prepEndSec`、`recStartSec`、`recEndSec`），同时在 `manifest.json` 中写入 `sourceBvid`、`sourceCid`、`sourcePage`、`videoTimeline` 与统一的 `videoSource`（`provider: "bilibili"`）：
- **听原音（`aListen`）**：`listenStartMs = max(0, (prepStartSec - recDur) * 1000)` 至 `listenEndMs = prepStartSec * 1000`，`muted: false`。
- **消音跟读（`aRecord`）**：`recordStartMs = recStartSec * 1000` 至 `recordEndMs = recEndSec * 1000`，`muted: true`。

---

### 2.2 Pexels / Pixabay / Coverr / Wikimedia（AI 生成卷高清长视频素材源）

- **长片段高清视频优先（零静态图片拼接）**：
  - `server/part_a_video.py` 删除全部视频/图片字节下载与 `ffmpeg` 视频拼接逻辑，并移除 Wikimedia 静态位图抓取；仅调用各平台视频搜索 API 提取**横屏高清（>= 1280×720，优先 1080p）长片段视频（目标约 1 分钟，单段 >= 45s 优先）**直链元数据（`url`、`fallbackUrl`、`posterUrl`、`durationSec`、`width`、`height`、`kind: "video"`）。
  - 供应商优先级默认 `Pexels -> Pixabay -> Coverr -> Wikimedia Commons HD 视频`（均支持多 Key 轮换与限流/失败自动冷却切换）。若仅检索到 15–44s 短片段，则挑选最少数量的最长高清视频无缝覆盖约 60s 时长（严格连续无 1ms 缝隙）。
  - Coverr 下载统计（`PATCH /videos/{id}/stats/downloads`）仅对最终选中的素材轻量上报。
  - `server/app.py` 仅合成纯音频 `audio/partA.mp3`（`edge-tts` + `loudnorm` + 可选钢琴 BGM，约 480 KB），并将 `partA.videoSource`（`mode: "clip_playlist"`）写入 `manifest.json`。
  - **不再生成或打包 `video/partA.mp4`，`GET /videos/{filename}` 永久返回 `HTTP 410 Gone`**。
- **客户端 `clipPlaylist` 同步机制**：
  - **画面层**：全平台（Web 与 Native）均优先播放 **HD 主流地址**（失败时自动回退至 `fallbackUrl`），`media_kit` 恒定静音（`volume = 0.0`）+ `PlaylistMode.single` 播放当前时间槽对应的视频直链。
  - **音频与主时钟层**：
    - 听原音（`muted == false`）：由 `BoostedAudioPlayer` 播放 `.zip` 内置的 `audio/partA.mp3`，驱动画面片段切换与 `SubtitleCue` 字幕同步。
    - 消音跟读（`muted == true`）：完全静音，由高精度 `Stopwatch` + 50ms 定时器作为主时钟，严格按毫秒同步画面切换与 `SubtitleCue` 字幕。
- **Token 时效说明**：Coverr 生产档直链带 `?token=`（一般至少 24 小时有效），若后续接入过期直链，可通过 `GET /api/video/resolve?provider=pexels&query=...&min_duration=45` 重新获取。

---

### 2.3 YouTube（官方嵌入兼容源）

- **合规边界**：严格遵守 YouTube 服务条款（ToS），**禁止**在服务端或客户端提取/落盘缓存原始视频流。
- **接入方式**：使用官方无 Cookie 嵌入域：
  `https://www.youtube-nocookie.com/embed/{videoId}?enablejsapi=1&controls=0&modestbranding=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3`
- **Web 端控制**：`YoutubeEmbedView` 通过 `dart:ui_web` + `HTMLIFrameElement` 渲染，利用 `window.postMessage` 向 YouTube IFrame Player API 发送 `mute` / `unMute` / `setVolume` / `seekTo` / `playVideo` / `pauseVideo` 指令，并监听 `infoDelivery`（`currentTime` / `playerState`）配合 100ms 本地插值定时器驱动毫秒字幕与 `clipEndMs` 自动结束。
- **Native 端兜底**：不引入额外重型 WebView 原生插件，通过统一接口展示嵌入提示与同步字幕时钟，保证 Android / Windows CI 零构建风险。

---

## 3. 统一数据契约（`PartAVideoSource`）

```json
{
  "provider": "bilibili | youtube | pexels | pixabay | coverr | wikimedia | stock_playlist | direct_url",
  "mode": "single_stream | clip_playlist | youtube_embed",
  "hasAudioTrack": true,
  "bvid": "BV1MS4y1673R",
  "cid": 32035898100,
  "page": 1,
  "youtubeId": null,
  "url": null,
  "embedUrl": null,
  "durationMs": 285800,
  "cacheKey": "bili_BV1MS4y1673R_32035898100",
  "window": {
    "listenStartMs": 16000,
    "listenEndMs": 78800,
    "recordStartMs": 225000,
    "recordEndMs": 285800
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

向后兼容性：旧版 `.zip` 仅含 `videoAsset: "video/partA.mp4"` 或 `videoUrl: "https://..."` 时，`CelstPaper.effectivePartAVideoSource` 自动转换为兼容源对象，既有 3 套内置 AI 卷与单元测试无需改动。

---

## 4. 客户端缓存策略对比

| 平台 | 直链元数据缓存 | 视频字节缓存 | 关键机制 |
| --- | --- | --- | --- |
| **Android / Windows (Native)** | 内存 TTL（按 `expiresAt - 5min` 过期） | `tempDir/opencelst_video_cache`（上限 **250 MB** LRU） | 并发去重、`.part` 下载后原子重命名、后台预缓存、YouTube 显式跳过 |
| **Web (浏览器)** | 内存 TTL（按 `expiresAt - 5min` 过期） | 浏览器原生 HTTP Range Cache | 不使用 IndexedDB 囤积大视频、`<meta name="referrer" content="no-referrer">` 保证 B站 CDN 206 |
| **VPS 后端** | 内存 TTL（15 分钟，最多 500 条） | **严禁缓存视频文件** | 仅返回 JSON 解析结果，`GET /videos/{filename}` 返回 `410 Gone` |
