<p align="center">
  <img src="https://app.opencelst.cv/logo.png" alt="OpenCELST Logo" width="144" />
</p>

<h1 align="center">OpenCELST</h1>

<p align="center">
  <strong>开源版广东高考英语听说（CELST）全真模拟与训练系统</strong>
</p>

<p align="center">
  <a href="https://opencelst.cv">产品介绍页</a> ·
  <a href="https://app.opencelst.cv">在线练习</a> ·
  <a href="https://opencelst.cv/download">下载客户端</a>
</p>

**OpenCELST**是一个面向广东高考英语听说考试考生的，开源的人机对话模拟与日常听说训练项目，接入与高考同源科大讯飞语音评测,提供模 拟评分参考。基于 **MIT License** 开源。本项目为独立运作的**非公益项目**，不属于免费公益服务：云端服务器、语音评测与大模型 API 调用、带宽及持续维护均存在实际运行成本，OpenCELST Premium 服务用于支持系统稳定运转与长期维护（官方亦会不定时发放兑换码活动）。项目采用 **Flutter** 单代码库构建，跨 **Web / Android / iOS / Windows / MacOS / Linux** 全平台运行，配合 **GitHub Actions** 云端自动构建发布与 **Python AI 出卷配音工具链**，无需在本地安装重型编译器。

---

## 核心特性

- **全真 CELST 机考与前卫优雅的响应式界面**
  - 自适应桌面横屏与手机竖屏布局，兼顾大屏沉浸与移动单手操作体验。
  - **首页选卷与 AI 出卷**：支持按年份筛选并下拉「选择试题」（内置 **48 套 2016–2026 广东高考真题** `2016-A`～`2026-D`；在线题库多套整卷 + 多套专项模块特训题目）、严格导入符合规范的 `.zip` 试卷包（支持全卷与 `part_a` / `part_b` / `part_c` 专项包），以及「AI 生成新卷」（支持 **基础入门 / 标准实战 / 进阶突破 / 极限挑战** 难度选择，系统**均衡轮询 `Vimeo / Europeana / Coverr` 并支持 `Pexels / Pixabay / Wikimedia Commons` 自动降级抓取高清横屏 Part A 视频直链，VPS 零视频存储/转码**，并据画面编写 95～115 词字幕；AI 生卷成功后自动选中并显示在首页）。
  - **板块特训、Aure 助手与历史成绩分析**：首页内置 Part A / B / C 专项特训入口（真题库与「更多在线资源」分离）；**Aure** AI 助手支持多会话、图片/文档附件与实时网页检索；内置纯净浏览器支持 **必应（国内版）/ 百度 / Google / DuckDuckGo** 四个搜索引擎；历史成绩页提供趋势图、成绩分布饼图（三列右对齐单行百分比）与诊断报告。
  - **独立设备试音页与防自动锁屏**：进入后自动播放中英试音音频（`assets/audio/soundcheck.mp3`），放音音量与录音音量均采用 **36 dB 感知线性对数曲线**（Web 端用户音量置于压缩限幅器之后，native libmpv 抵消立方曲线），拖动 **0%～100%** 进度条体感均匀；试音录音固定 **10 秒倒计时自动结束**（可点击「跳过试音」直接进入考试）。试音、正式考试与自由练习全流程均启用跨平台屏幕常亮（Web Screen Wake Lock API + 原生平台常亮通道），防止自动锁屏。
  - **完整机考流程（1:1 还原广东高考英语听说考试）**：开场导语（`assets/audio/exam_intro.mp3`，Part B/C 停顿与 A/B 一致）→ **Part A 模仿朗读（20 分**：题型说明 → 看视频原声 → 准备指令 + 60 秒练读 → 再听指令 + 5 秒倒计时 + 原声 → 录音指令 + 5 秒倒计时 + 滴声消音跟读录音）→ **Part B 角色扮演（16 分**：题型说明 → 30 秒情景阅读 + 叠加红色大数字 3-2-1 → 对话 1 遍 → 三问说明 → 3×[20 秒准备 + 滴声 10 秒提问 + 电脑回答 2 遍（间隔 5 秒）] → 五答说明 → 5×[引导语 + 2.7 秒停顿 + 提问 2 遍（间隔 5 秒） + 10 秒准备 + 滴声 10 秒作答]）→ **Part C 故事复述（24 分**：题型说明 → 15 秒看梗概与关键词 → 故事第 1 遍 → 5 秒倒计时 → 故事第 2 遍 → 60 秒准备 → 复述指令 + 5 秒倒计时 + 滴声 120 秒复述；录音阶段自动隐藏梗概与关键词）。
- **考后统一批量评分与诊断成绩单**
  - 考中录音全程暂存于内存（零 `dart:io File` 依赖，规避考中网络抖动），交卷后统一并发上传评分。
  - 按广东高考规则 `round(卷面 60 分 ÷ 3)` 折算为 **20 分制**：
    - **Part A**：准确度 / 流利度 / 完整度三维评分、红黄绿逐词着色、错词音素提示与切片回放、个人录音与示范原音对比。
    - **Part B / C**：语音转写文本、核心要点命中/遗漏诊断与参考答案对比。
- **多账号密钥池与多引擎自动容灾**
  - 源码仓库 **0 明文密钥**，所有凭证在构建阶段通过 **GitHub Secrets / `--dart-define`** 注入。
  - `XfKeyPool` 支持讯飞多账号轮询：遇到 `11200`（总额度耗尽/未授权）、`11201`（当日上限）或 `10114` / `11202` / `11203`（并发或 QPS 限流）时自动冷却并切换下一可用账号，无缝重推内存音频。
  - 开放题判分、AI 出卷与 Aure 助手内置默认通道统一使用 **讯飞星火 spark-x2.6-4b**；用户配置**自定义大模型接口**（支持 OpenAI / Anthropic / Gemini 规范）并拉取模型列表后，自定义模型与内置模型地位等同，均可用于 **AI 助手、生卷与多模型加权评分**（超过 3 个模型时以名称搜索弹窗选择）。
  - 未配置评测凭证时，自动回退为本地演示评分模式，完整体验全部机考与回放流程。
- **标准化题库包 `.zip` 与 AI 出卷体系**
  - 单文件 `.zip`（根目录 `manifest.json` + `media/` 媒体目录），支持全卷（`full`）与专项（`part_a` / `part_b` / `part_c`），Part A 支持内嵌 `media/partA/video.mp4` 或外链 `partA.videoSource`（`clip_playlist` / `single_stream` / `youtube_embed` / `vimeo_embed`），Python 与 Rust 原生校验器共用同一套契约，三端内存中直接解压导入（详见 [`docs/PAPER_PACK_SPEC.md`](docs/PAPER_PACK_SPEC.md) 与 [`docs/VIDEO_STREAMING_ARCHITECTURE.md`](docs/VIDEO_STREAMING_ARCHITECTURE.md)）。
- **全平台云端自动构建与发布**
  - 推送 `main` 分支后自动运行 `flutter analyze` 与 `flutter test`，自动部署 Web 至 Cloudflare Pages，并编译**正式签名 Android APK**（`cv.opencelst.app`，分 ABI + `apksigner` 证书校验）、**未签名 iOS IPA**（`OpenCELST-iOS-unsigned.ipa`，`macos-latest` 构建，含麦克风权限）、**Windows x64 EXE**、**MacOS Universal DMG**（`OpenCELST-MacOS-Universal.dmg`，Apple Silicon + Intel 通用包）与**单文件 Linux x86_64 AppImage** 上传至 Actions Artifacts 及唯一的滚动 `preview`（Alpha 预发布，新构建覆盖旧包）GitHub Release。所有安装包入口（官网下载页、API 与客户端自动更新）优先走国内镜像（Cloudflare R2），并以 GitHub Releases 作为自动回退。正式稳定版通过推送版本标签或手动选择 `stable` 渠道单独发布为正式 Release。

---

## 技术栈

- **客户端框架**：Flutter（Dart `>=3.5.0 <4.0.0`），原生 `StatefulWidget` 状态管理，字体、品牌图片与考场引导音频托管于独立**私有**资源仓库 [`Yuan0-o/OpenCELST-resources`](https://github.com/Yuan0-o/OpenCELST-resources)（CI 通过 Secret `OPENCELST_RESOURCES_TOKEN` 自动拉取，本地运行 `OPENCELST_RESOURCES_TOKEN=... python3 tools/fetch_resources.py --groups app,server` 或使用 `--source-dir` 获取）
- **音频采集与播放**：`record`（16kHz / 16-bit / 单声道 PCM 流式采集 + 内存 WAV 封装）+ `audioplayers`
- **评测与 AI 接口**：讯飞语音评测 ISE（`/v2/open-ise`）、语音听写 IAT（`/v2/iat`，支持长语音静音平滑分段）、星辰 MaaS **spark-x2.6-4b**（`https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions`，`Bearer ak-...` 鉴权），并支持 OpenAI / Anthropic / Gemini 自定义大模型接口与多供应商加权评分（`web_socket_channel`、`http`、`crypto`、`http_parser`）
- **解析与本地存储**：`xml`、`archive`、`file_picker`、`shared_preferences`
- **出卷与配音工具链**：Python 3.12+、`edge-tts`（Part A 旁白使用美式 Neural 音色 `en-US-AndrewNeural`，可选女声 `en-US-AriaNeural`，`rate=-6%`；Part B/C 使用英音 `en-GB-SoniaNeural` / `en-GB-RyanNeural`，`rate=-10%`）+ `ffmpeg`（`-11 LUFS` 响度标准化、64kbps 单声道 24kHz MP3）、Rust 原生加速模块（`opencelst-core`，与 `tools/validate_pack.py` 共用校验规则）、FastAPI + Uvicorn + Caddy（可选自建配音后端）
- **CI/CD 与托管**：GitHub Actions、Cloudflare Pages、GitHub Releases

---

## 导入试卷 ZIP 格式规范（`.zip`）

客户端首页「导入试卷」**仅支持 `.zip` 压缩包**（UTF-8 编码），并在导入时自动进行完整结构与素材校验。导入器支持全卷与专项（通过 `manifest.section` 声明：`full` 为默认全卷，或 `part_a` / `part_b` / `part_c` 单板块专项）。完整字段与 `flow` / `prompts` 自定义规范见 [`docs/PAPER_PACK_SPEC.md`](docs/PAPER_PACK_SPEC.md)。

### 1. 压缩包目录结构（位于 ZIP 根目录）

```text
my-paper.zip
├── manifest.json                 # 【必填】试卷元数据、section、题目文本、flow 流程参数与媒体索引
└── media/
    ├── partA/                    # section 为 full 或 part_a 时使用
    │   ├── video.mp4             # 【可选/离线】Part A 朗读视频（H.264/AAC MP4，须 > 10KB；内嵌时可省略 audio.mp3）
    │   ├── audio.mp3             # 【条件必填】Part A 示范朗读音频（须 > 1KB；AI 生成卷仅打包此音频，不内嵌视频）
    │   └── subtitles.srt         # 【可选】Part A 外挂 SRT/VTT 字幕（UTF-8，自动解析）
    ├── partB/                    # section 为 full 或 part_b 时使用
    │   ├── dialogue.mp3          # 【必填】Part B 双人对话音频（单遍，默认播放 1 遍，须 > 1KB）
    │   ├── reply1.mp3            # 【必填】三问第 1 题电脑回答音频（单遍，考试中默认播放 2 遍，间隔 5 秒）
    │   ├── reply2.mp3            # 【必填】三问第 2 题电脑回答音频
    │   ├── reply3.mp3            # 【必填】三问第 3 题电脑回答音频
    │   ├── question1.mp3         # 【必填】五答第 1 题英文提问音频（仅题目本体，单遍，考试中默认播放 2 遍，间隔 5 秒）
    │   ├── question2.mp3         # 【必填】五答第 2 题英文提问音频
    │   ├── question3.mp3         # 【必填】五答第 3 题英文提问音频
    │   ├── question4.mp3         # 【必填】五答第 4 题英文提问音频
    │   └── question5.mp3         # 【必填】五答第 5 题提问音频
    ├── partC/                    # section 为 full 或 part_c 时使用
    │   └── story.mp3             # 【必填】Part C 故事独白音频（单遍，考试中默认播放 2 遍，间隔 5 秒，须 > 1KB）
    └── prompts/                  # 【可选】覆盖内置系统引导语音频（通过 manifest.prompts 映射，须 > 1KB）
        └── *.mp3
```

> 音频建议编码：MP3 单声道、64kbps、24kHz（响度标准化 `-11 LUFS`），所有文字与 JSON 文件须为 **UTF-8** 编码。导入时自动忽略 `__MACOSX/` 目录，但 **`manifest.json` 必须位于 ZIP 根目录**。AI 生成的 `.zip` 试卷包**不会内嵌视频文件**，仅打包 `media/partA/audio.mp3` 并通过 `partA.videoSource` 写入高清视频外链直链；若手工制作离线包且放入了 `media/partA/video.mp4`、`media/partA/subtitles.srt` 或 `media/partA/subtitles.vtt`，即使未在 `manifest.json` 中显式填写路径，客户端也会自动绑定与解析。

### 2. `manifest.json` 完整示例

```json
{
  "id": "my-paper-001",
  "section": "full",
  "title": "自定义模拟卷 · 校园环保",
  "description": "可选的试卷说明",
  "flow": {
    "partAPrepSec": 60,
    "partAListenAgainCountdownSec": 5,
    "partARecordCountdownSec": 5,
    "partBScenarioReadSec": 30,
    "partBCountdownSec": 3,
    "partBAskPrepSec": 20,
    "partBAskRecordSec": 10,
    "partBReplyPlayCount": 2,
    "partBReplyGapMs": 5000,
    "partBAnsLeadPauseMs": 2700,
    "partBAnsPlayCount": 2,
    "partBAnsGapMs": 5000,
    "partBAnsPrepSec": 10,
    "partBAnsRecordSec": 10,
    "partCSynopsisReadSec": 15,
    "partCInterPlayGapSec": 5,
    "partCPrepSec": 60,
    "partCRetellCountdownSec": 5,
    "partCRecordSec": 120
  },
  "prompts": {
    "partA_prep": "media/prompts/partA_prep.mp3"
  },
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "media/partA/audio.mp3",
    "videoSource": {
      "provider": "pexels",
      "mode": "clip_playlist",
      "hasAudioTrack": false,
      "durationMs": 59000,
      "clips": [
        {
          "url": "https://videos.pexels.com/video-files/123456/123456-hd_1920_1080_30fps.mp4",
          "fallbackUrl": "https://videos.pexels.com/video-files/123456/123456-sd_960_540_30fps.mp4",
          "posterUrl": "https://images.pexels.com/videos/123456/pexels-photo-123456.jpeg",
          "kind": "video",
          "startMs": 0,
          "endMs": 59000,
          "provider": "pexels",
          "assetId": "123456",
          "title": "urban morning park",
          "durationSec": 61.5,
          "width": 1920,
          "height": 1080
        }
      ]
    },
    "burnedInSubtitles": false,
    "subtitles": [
      { "startMs": 0, "endMs": 4200, "text": "First sentence shown on screen." },
      { "startMs": 5500, "endMs": 9800, "text": "Second sentence shown on screen." }
    ],
    "text": "95 to 115 words English passage without any parentheses or brackets.",
    "highlightSentence": "First sentence shown on screen.",
    "speakerHint": "en-US-AndrewNeural",
    "prepareSec": 60,
    "recordSec": 59,
    "durationSec": 59
  },
  "partB": {
    "title": "Part B Role Play（角色扮演）",
    "fullScore": 16,
    "scenarioZh": "角色：你是Mary。\n任务：(1) 与朋友Tom谈论校园环保的话题；\n(2) 根据谈话内容回答另一朋友的提问。",
    "vocabLabel": "参考词汇",
    "vocabHints": ["recycle（回收利用）", "volunteer（志愿者）"],
    "dialogueAudio": "media/partB/dialogue.mp3",
    "dialoguePlayCount": 1,
    "dialogueTranscript": "W: Hi Tom...\nM: Hello Mary...",
    "threeQuestions": [
      {
        "promptZh": "你们是什么时候举办这个活动的？",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["when", "hold", "event"],
        "references": ["When did you hold the event?"],
        "computerReplyAudio": "media/partB/reply1.mp3",
        "computerReplyTranscript": "We held it last Saturday morning.",
        "replyPlayCount": 2,
        "replyGapMs": 5000
      },
      {
        "promptZh": "谁负责组织志愿者？",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["who", "organize", "volunteers"],
        "references": ["Who organized the volunteers?"],
        "computerReplyAudio": "media/partB/reply2.mp3",
        "computerReplyTranscript": "Our class monitor organized all the volunteers.",
        "replyPlayCount": 2,
        "replyGapMs": 5000
      },
      {
        "promptZh": "这个活动带来了什么变化？",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["what", "change", "bring"],
        "references": ["What change did the event bring?"],
        "computerReplyAudio": "media/partB/reply3.mp3",
        "computerReplyTranscript": "The campus became much cleaner than before.",
        "replyPlayCount": 2,
        "replyGapMs": 5000
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "media/partB/question1.mp3",
        "questionEn": "When did they hold the event?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["last Saturday morning"],
        "references": ["Last Saturday morning."],
        "questionPlayCount": 2,
        "questionGapMs": 5000,
        "includesLeadIn": false
      },
      {
        "questionAudio": "media/partB/question2.mp3",
        "questionEn": "Who organized the volunteers?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["class monitor"],
        "references": ["Their class monitor."],
        "questionPlayCount": 2,
        "questionGapMs": 5000,
        "includesLeadIn": false
      },
      {
        "questionAudio": "media/partB/question3.mp3",
        "questionEn": "Where did they put the recycling posters?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["teaching buildings"],
        "references": ["Near the teaching buildings."],
        "questionPlayCount": 2,
        "questionGapMs": 5000,
        "includesLeadIn": false
      },
      {
        "questionAudio": "media/partB/question4.mp3",
        "questionEn": "How many students joined the activity?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["forty students"],
        "references": ["About forty students."],
        "questionPlayCount": 2,
        "questionGapMs": 5000,
        "includesLeadIn": false
      },
      {
        "questionAudio": "media/partB/question5.mp3",
        "questionEn": "What change did the event bring to the campus?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["cleaner"],
        "references": ["It became much cleaner."],
        "questionPlayCount": 2,
        "questionGapMs": 5000,
        "includesLeadIn": false
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：1 句精炼中文（25～45 字）交代主角、起因、转折与结局。",
    "keywords": [
      { "en": "recycle", "zh": "回收" },
      { "en": "poster", "zh": "海报" },
      { "en": "encourage", "zh": "鼓励" },
      { "en": "teamwork", "zh": "团队合作" },
      { "en": "proud", "zh": "自豪的" }
    ],
    "storyAudio": "media/partC/story.mp3",
    "storyTranscript": "185 to 210 words English story monologue without parentheses or brackets.",
    "playCount": 2,
    "synopsisReadSec": 15,
    "interPlayGapSec": 5,
    "prepareSec": 60,
    "retellCountdownSec": 5,
    "recordSec": 120,
    "keyPoints": [
      "Core scoring point 1",
      "Core scoring point 2"
    ],
    "sampleAnswer": "Third-person retelling sample answer."
  }
}
```

> 上述示例展示了 AI 生成卷常用的外链视频播放列表（`mode: "clip_playlist"`）。

### 3. Part A 视频形态与 `videoSource` 字段规范

`.zip` 试卷包的 Part A 支持以下 **4 种视频形态**（`partA.videoSource.provider` 支持全部协议值：`pexels` / `pixabay` / `coverr` / `vimeo` / `europeana` / `wikimedia` / `stock_playlist` / `direct_url` / `bilibili` / `youtube`）：

| 视频形态 | `manifest.json` 关键配置 | 音频要求 | 说明 |
| --- | --- | --- | --- |
| **AI 自动抓取外链播放列表**（AI 生成卷默认） | `partA.videoSource`：`mode: "clip_playlist"`、`hasAudioTrack: false`、`durationMs`、`clips[]` | **`media/partA/audio.mp3` 必填（> 1KB）** | 不内嵌 `video.mp4`（打包时显式移除 `videoAsset` 与 `videoUrl`）；`clips[]` 按时间轴严格连续无 1ms 缝隙，每项含 `url`、`fallbackUrl`、`posterUrl`、`kind: "video"`、`startMs`、`endMs`、`provider`、`assetId`、`title`、`durationSec`、`width`、`height` |
| **离线内嵌视频** | `partA.videoAsset: "media/partA/video.mp4"`（文件须 > 10KB） | 可省略 `partA.modelAudio` | 手工制作离线包时放入 `media/partA/video.mp4` 也可省略字段自动绑定 |
| **单流外链** | `partA.videoSource`：`mode: "single_stream"`，`provider: "direct_url"` 或 `"bilibili"` | 未内嵌 `videoAsset` 时 **`modelAudio` 必填（> 1KB）** | `direct_url` 支持 `url`、可选 `backupUrls`、毫秒时间窗 `window: { listenStartMs, listenEndMs, recordStartMs, recordEndMs }` 或秒级 `videoTimeline`；`bilibili` 使用 `bvid`、`cid`、`page`（兼容 `partA` 快捷字段 `sourceBvid` / `sourceCid` / `sourcePage`） |
| **官方无 Cookie / 平台嵌入** | `partA.videoSource`：`mode: "youtube_embed"`（`provider: "youtube"`）或 `mode: "vimeo_embed"`（`provider: "vimeo"`） | 未内嵌 `videoAsset` 时 **`modelAudio` 必填（> 1KB）** | 通过 `youtube-nocookie.com` 或 `player.vimeo.com` 官方嵌入，不提取也不缓存原始视频流 |

### 4. 必填字段与强校验规则

校验规则在 `tools/validate_pack.py`、`rust/crates/opencelst-core/src/pack.rs` 与客户端 `lib/core/papers/paper_repository.dart` 中保持 1:1 一致：

| 模块 | 关键字段 / 文件 | 校验要求 |
| --- | --- | --- |
| 顶层 | `id`、`title`、`section` | `id`/`title` 必填且非空；`section` 可选（默认 `full`，仅支持 `full` / `part_a` / `part_b` / `part_c`）；必须为合法 `.zip`（`PK` 文件头）且根目录含 JSON 对象形式的 `manifest.json` |
| 流程/引导 | `flow`、`prompts` | 均为可选对象；`flow` 数值须为有限非负数（拒绝 `NaN` / `Infinity` / 布尔值）；`prompts` 路径非空且音频真实存在（> 1KB） |
| Part A（`full` / `part_a`） | `text`、`modelAudio`、`videoAsset` | `text` 非空且**禁止出现** `()` `[]`；`modelAudio` 与 `videoAsset` 不可同时为空（已内嵌 `videoAsset` 且 > 10KB 时可省略 `modelAudio`；**使用外链 `videoSource` 而未内嵌 `videoAsset` 时，`modelAudio` 仍不可为空且须 > 1KB**） |
| Part A 字幕与时间轴 | `subtitles` / `subtitles.srt`、`videoTimeline` | 字幕若填写须为数组且每条满足有限数 `0 <= startMs <= endMs`、`text` 非空（留空时自动解析 `media/partA/subtitles.srt` 或 `.vtt`）；`videoTimeline` 若存在须含有限非负 `listenStartSec`、`listenEndSec`、`recStartSec`、`recEndSec`，且 `listenEndSec > listenStartSec`、`recEndSec > recStartSec` |
| Part A 视频源 | `videoSource` | 若存在须含非空 `provider` 与 `mode`；`clips` 若存在须为数组且每条 `clips[i].url` 以 `http://` 或 `https://` 开头 |
| Part B 情景（`full` / `part_b`） | `scenarioZh`、`dialogueAudio` | 中文情景提示词非空；对话音频须存在且 > 1KB；`dialoguePlayCount` 仅允许 `1` 或 `2`（默认 `1`） |
| Part B 三问（`full` / `part_b`） | `threeQuestions` | **必须正好 3 题**；每题 `promptZh`、`computerReplyTranscript` 非空，对应回答音频存在且 > 1KB，`replyPlayCount` 仅允许 `1` 或 `2`（默认 `2`），`replyGapMs` 须为非负有限数（默认 `5000`） |
| Part B 五答（`full` / `part_b`） | `fiveAnswers` | **必须正好 5 题**；每题 `questionEn` 非空，对应提问音频存在且 > 1KB，`questionPlayCount` 仅允许 `1` 或 `2`（默认 `2`），`questionGapMs` 须为非负有限数（默认 `5000`） |
| Part C（`full` / `part_c`） | `storyHintZh`、`keywords`、`storyAudio`、`storyTranscript`、`keyPoints` | 全部必填且非空（`keywords` 与 `keyPoints` 须为非空数组）；`storyAudio` > 1KB；`storyTranscript` **禁止出现** `()` `[]` |

### 5. 本地打包与校验命令

```bash
# 使用配音打包工具一键合成音频并打包（支持 full | part_a | part_b | part_c）
python3 tools/tts_packager.py --in work/my-paper --topic "校园环保" --section full

# 或在包含 manifest.json、media/ 的目录内手动打包（确保 manifest.json 在 zip 根目录）
zip -r my-paper.zip manifest.json media/

# 使用项目自带校验器提前校验（Python 与 Rust 原生加速共享同一契约）
python3 tools/validate_pack.py my-paper.zip
```

---

## Part A 视频抓取与分发来源

OpenCELST 采用**零 VPS 外站视频存储、零静态图片拼接**架构（核心实现位于 `server/part_a_video.py` 与 `server/video_resolver.py`；旧视频代理端点 `GET /videos/{filename}` 固定返回 `HTTP 410 Gone`）。完整流式播放与缓存架构见 [`docs/VIDEO_STREAMING_ARCHITECTURE.md`](docs/VIDEO_STREAMING_ARCHITECTURE.md)。

### 1. AI 生成模拟卷的视频抓取来源与打包流程（多源高清直链 + 四层自动降级）

每次生成包含 Part A 的模拟卷或专项卷时，后端（`server/part_a_video.py` 与 `server/app.py`）执行以下端到端流程：

1. **主题抽样**：从内置 20 组纪录片视觉主题（`DOCUMENTARY_SEED_THEMES`）中随机抽取 2 组作为检索种子。
2. **四层自动降级抓取策略（Tier 1 → Tier 4）**：
   - **Tier 1（Vimeo / Europeana / Coverr 均衡轮询 + 完整视频优先）**：默认按 `PARTA_VIDEO_PROVIDER_ORDER`（`vimeo,europeana,pexels,pixabay,coverr`）过滤已配置凭证的平台，并在 `PARTA_VIDEO_PROVIDER_ROTATION=1`（默认开启）时轮询均衡使用 **`Vimeo`、`Europeana`、`Coverr`**（当配置了 Vimeo 或 Europeana 且未显式覆盖顺序时，三者共同组成主力轮询池，故障自动切换；单段优先 `>= 60s` 上限 `600s` 完整视频，若当前轮询源的多段高清动态视频已覆盖目标时长亦直接选用，Coverr 自动过滤图片/缩略图 URL 并优先排除 `still shot` 静帧镜头）。
   - **Tier 1b / 2（备选完整源与热门兜底）**：主力池均无可用视频时降级至备选完整源（Pexels / Pixabay）与 Pexels Popular（`/v1/videos/popular`）。
   - **Tier 3（免 Key 兜底）**：**Wikimedia Commons**（`https://commons.wikimedia.org/w/api.php`，`generator=search` + `filemime:video/webm` + `prop=videoinfo`，要求拉丁标题、横屏高清 WebM/MP4、原文件 `<= 80MB`，排除 Ogg/Theora/QuickTime，宽松时长下限 `20s`）。
   - **Tier 4（离线终极回退）**：`gradient_fallback` 纯动态渐变画布 + `media/partA/audio.mp3` + 毫秒级同步字幕，**绝不使用静态图片拼接视频**。
3. **看画面写稿与零存储打包**：将抓取片段的 `title`、`description`、`tags`、`duration_sec` 注入 Prompt，由模型据此编写 95～115 词 `partA.text`；再由 `edge-tts` + `ffmpeg` 合成 58～62 秒纯音频 `media/partA/audio.mp3` 与词级对齐毫秒字幕 `partA.subtitles`，将视频直链组装为 `partA.videoSource`（`mode: "clip_playlist"`）写入 `manifest.json`（显式移除 `videoAsset` 与 `videoUrl`，不向 `.zip` 内嵌 `.mp4`），并通过 `validate_pack` 校验。

多 Key/Token 轮换与故障切换策略：`Vimeo`、`Europeana`、`Coverr`、`Pexels`、`Pixabay` 均支持带冷却的轮换（遇限流 / `401` / `403` 按响应头 `Retry-After` 或默认 `300s` 冷却并切换下一可用凭证），且默认开启 `PARTA_VIDEO_PROVIDER_ROTATION=1` 在所有主力平台间轮询均衡使用：

| 优先级 | 来源 | 抓取 API 端点 | 筛选规则与备注 | 环境变量 |
| --- | --- | --- | --- | --- |
| 1 | **Vimeo** | `https://api.vimeo.com/videos` | API 3.4（`Authorization: Bearer`，`public` 只读），优先 `filter=CC` 并自动回退 `filter=embeddable`；有 `play.progressive` / `files` / `download` 时输出横屏 MP4/WebM，仅 `public` 权限时输出合规 `vimeo_embed` 嵌入地址与封面图；支持 OAuth `client_credentials` 与冷却轮换 | `VIMEO_ACCESS_TOKEN` / `VIMEO_TOKEN` / `VIMEO_API_KEY` / `VIMEO_ACCESS_TOKEN_<N>` / `VIMEO_ACCESS_TOKENS` / `VIMEO_CLIENT_ID` + `VIMEO_CLIENT_SECRET` |
| 2 | **Europeana** | `https://api.europeana.eu/record/v2/search.json` | `X-Api-Key` 请求头鉴权，`qf=TYPE:VIDEO`、`reusability=open`、`media=true`、`profile=rich`，解析数字/ISO-8601/时钟/文本时长，优先 HTTPS MP4/M4V 并支持 WebM（排除 `.ogv` 与缩略图）；支持冷却轮换 | `EUROPEANA_API_KEY` / `_2...` / `EUROPEANA_API_KEYS` |
| 3 | **Coverr** | `https://api.coverr.co/videos` | 与 Vimeo / Europeana 一同作为主力轮询源；仅横屏，过滤图片/缩略图并优先排除 `still shot` 静帧描述；仅对最终选中素材上报 `PATCH /videos/{id}/stats/downloads`；支持冷却轮换 | `COVERR_API_KEY` / `_2...` / `COVERR_API_KEYS` |
| 4 | **Pexels** | `https://api.pexels.com/v1/videos/search`（兜底 `/v1/videos/popular`） | 备选完整源；横屏高清 MP4，优先 1080p 长视频，带降级流与封面图；支持冷却轮换 | `PEXELS_API_KEY` / `_2...` / `PEXELS_API_KEYS` |
| 5 | **Pixabay** | `https://pixabay.com/api/videos/` | 备选完整源；`video_type=film`、`safesearch=true`、`min_width=1280`、`min_height=720`；支持冷却轮换 | `PIXABAY_API_KEY` / `_2...` / `PIXABAY_API_KEYS` |
| 6 (Tier 3) | **Wikimedia Commons** | `https://commons.wikimedia.org/w/api.php` | **免 Key 兜底**；`generator=search` + `filemime:video/webm` + `prop=videoinfo`，要求拉丁标题、横屏高清 WebM/MP4（原文件 `<= 80MB`，排除 Ogg/Theora/QuickTime） | 无需 Key |

- **客户端直连播放与链接刷新**：客户端直接从原平台 CDN 拉流（Native 端 250MB LRU 文件缓存 + 双槽预加载；Web 端浏览器 HTTP Range 缓存）。若带令牌直链（如 Coverr `?token=`）过期，可通过无状态接口 `GET /api/video/resolve` 重新获取（内存 LRU + TTL 缓存最多 500 条、零落盘、零视频字节代理：B站直链 15 分钟 / `900s`，素材直链 30 分钟 / `1800s`，YouTube oEmbed 60 分钟 / `3600s`）。旧端点 `GET /videos/{filename}` 固定返回 `HTTP 410 Gone`。

### 2. 内置 48 套真题（2016–2026）视频分发

- 48 套真题媒体归档托管于 GitHub prerelease 标签 **`media-2016-2026`**，部署时解压至 VPS `/var/www/opencelst-media`，由 Nginx `location ^~ /media/` 静态直出（不经过 Python 应用层代理）。
- 主域名：`https://api.opencelst.cv/media/papers/<id>/partA.mp4`；备域名：`https://app.opencelst.cv/media/papers/<id>/partA.mp4`。
- `manifest` 配置为 `provider: "direct_url"`、`mode: "single_stream"`、`burnedInSubtitles: true`，并附带精确毫秒时间窗（`window.listenStartMs`～`listenEndMs` / `recordStartMs`～`recordEndMs`）。

### 3. 扩展与自制卷视频源

- **Bilibili（`bilibili`）**：调用 `https://api.bilibili.com/x/player/playurl`（失败自动拉取 `/x/web-interface/nav` 签名回退 `/x/player/wbi/playurl`）解析 720p H.264+AAC MP4 `durl` 直链（支持可选 `BILIBILI_SESSDATA`）；Native 端附带 `Referer: https://www.bilibili.com/` 直连 CDN，Web 端通过 `/api/video/resolve`（缓存 15 分钟 / `900s`）获取约 1KB JSON 并在页面启用 `<meta name="referrer" content="no-referrer">` 后直连 B站 CDN（HTTP 206，零视频代理）。
- **YouTube（`youtube`）**：严格遵守 ToS，仅使用官方无 Cookie 嵌入域 `https://www.youtube-nocookie.com/embed/{videoId}?enablejsapi=1...`（可选 `youtube.com/oembed` 元数据缓存 60 分钟 / `3600s`），不提取也不缓存原始视频流。
- **ZIP 内嵌视频（`videoAsset`）**：自制离线包将 `media/partA/video.mp4` 随 `.zip` 一起打包，由客户端直接本地播放。

## 合规与免责声明

- 本项目为独立开发的开源非公益英语听说学习与模拟训练工具，与任何官方考试机构或第三方软件无隶属关系；在线服务的实际运行与维护需要承担服务器、接口与带宽等持续成本。
- 本项目**不包含**任何担保；使用者请自行准备合法授权的模拟练习素材。
- 模拟评分结果仅供日常学习与练习参考，不代表正式考试成绩。
- 请勿在公开仓库或公开分享的构建产物中暴露个人实名 API 凭证。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源，允许在保留版权与许可声明的前提下自由使用、修改与分发。
