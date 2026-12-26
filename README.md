<p align="center">
  <img src="assets/brand/logo.png" alt="OpenCELST Logo" width="144" />
</p>

<h1 align="center">OpenCELST</h1>

<p align="center">
  <strong>开源版广东高考英语听说（CELST）全真模拟与训练系统</strong>
</p>

<p align="center">
  <a href="https://opencelst.cv">在线练习 (opencelst.cv)</a> ·
  <a href="https://opencelst.cv/intro/">产品介绍页</a> ·
  <a href="https://yuan0-o.github.io/OpenCELST/">GitHub Pages</a> ·
  <a href="https://github.com/Yuan0-o/OpenCELST/releases/latest">下载客户端</a> ·
  <a href="docs/BRAND.md">品牌规范</a>
</p>

**OpenCELST**（当前版本 **v0.0.1**，包名 / Bundle ID **`cv.opencelst.app`**）是一个面向广东高考英语听说考试（CELST）的开源人机对话模拟与日常听说训练项目，基于 **MIT License** 开源。项目采用 **Flutter** 单代码库构建，跨 **Web / Android / iOS / Windows / macOS（Universal DMG）/ Linux（单文件 AppImage）** 全平台运行，配合 **GitHub Actions** 云端自动构建发布与 **Python AI 出卷配音工具链**，无需在本地安装重型编译器。

---

## 核心特性

- **全真 CELST 机考与极简响应式界面**
  - 自适应桌面横屏与手机竖屏布局，前端界面保持极简，不暴露 API 配置项。
  - **首页选卷与 AI 出卷**：支持按年份筛选（**全部 / 2025–2016**）并下拉选择内置题库（内置 **40 套 2016–2025 广东高考真题** `2016-A`～`2025-E`，已剔除早期示例卷）、严格导入符合规范的 `.zip` / `.celst.zip` 试卷包，以及「AI 生成新卷」（支持 **基础入门 / 标准实战 / 进阶突破 / 极限挑战** 难度选择，系统**随机抓取 Part A 视频素材并据画面编写 95～115 词字幕**与随机主题，生成后直接自动填入「选择在线试卷」下拉框）。
  - **40 套真题内置托管与 Part A 视频兼容**：40 套真题 JSON 索引与题目文本已直接内置于 `assets/papers/`（同时镜像于 `papers/real/` 与 `papers/index.json`），客户端启动即可离线加载全部 40 套真题目录与题目，**不依赖旧版示例卷**。Part A **不内嵌 B 站视频二进制**，仅保留统一视频源描述（`videoSource`）、B 站出处元数据（`sourceBvid` / `sourcePage` / `sourceUrl`）与精确分段 `videoTimeline`：原生端按需流式播放并自动缓存至本地临时目录供第 4 步消音跟读复用；若离线或远端受阻超过 6 秒，自动无缝降级为 **16:9 毫秒级字幕时间轴同步舞台**，完整兼容 `aIntro → aListen → aPrep → aRecord` 四步流程。
  - **独立设备试音页**：进入后停顿 **1.5 秒** 再自动播放中英试音音频（`assets/audio/soundcheck.mp3`），放音音量与录音音量均采用 **36 dB 感知线性对数曲线**（Web 端用户音量置于压缩限幅器之后，native libmpv 抵消立方曲线），拖动 **0%～100%** 进度条体感均匀；试音录音固定 **10 秒倒计时自动结束**（不支持手动停止，可点击「跳过试音」直接进入考试）。
  - **完整机考流程**：开场导语（`assets/audio/exam_intro.mp3`，页面清爽无底部进度条）→ **Part A 模仿朗读（20 分**：原音与跟读时长约 **60 秒上下**，随视频分段/实际长度自动适配，55～71 秒）→ **Part B 角色扮演（16 分**：听两遍对话 → 三问逐题作答 → 五答逐题盲听）→ **Part C 故事复述（24 分**：中文梗概与 5 个关键词常驻 → 听两遍 **1 分钟** 独白 → 60 秒准备 → **2 分钟** 复述）。
- **考后统一批量评分与诊断成绩单**
  - 考中录音全程暂存于内存（零 `dart:io File` 依赖，规避考中网络抖动），交卷后统一并发上传评分。
  - 按广东高考规则 `round(卷面 60 分 ÷ 3)` 折算为 **20 分制**：
    - **Part A**：准确度 / 流利度 / 完整度三维评分、红黄绿逐词着色、错词音素提示与切片回放、个人录音与示范原音对比。
    - **Part B / C**：语音转写文本、核心要点命中/遗漏诊断与参考答案对比。
  - 某题上传评分失败时录音仍保留在本地内存中，可在成绩单页面直接点击「重新上传评分」重试。
- **多账号密钥池与多引擎自动容灾**
  - 源码仓库 **0 明文密钥**，所有凭证在构建阶段通过 **GitHub Secrets / `--dart-define`** 注入。
  - `XfKeyPool` 支持讯飞多账号轮询：遇到 `11200`（总额度耗尽/未授权）、`11201`（当日上限）或 `10114` / `11202` / `11203`（并发或 QPS 限流）时自动冷却并切换下一可用账号，无缝重推内存音频。
  - 开放题判分按 **Gemini → OpenAI 兼容接口 → 讯飞星火 Spark-X2.6-4B** 顺序自动回退。
  - 未配置评测凭证时，自动回退为本地演示评分模式，完整体验全部机考与回放流程。
- **标准化题库包 `.celst.zip` 与 AI 出卷体系**
  - 单文件 zip（根目录 `manifest.json` + `audio/*.mp3`），三端内存中直接解压导入。
  - 支持客户端实时 AI 出卷、GitHub Actions 手动出卷、本地 Python 脚本出卷与可选 FastAPI 实时配音后端。
- **全平台云端自动构建与发布**
  - 推送 `main` 分支后自动运行 `flutter analyze` 与 `flutter test`，自动发布 Web 至 GitHub Pages（配置 Cloudflare Secrets 后同步部署 Cloudflare Pages），并编译**正式签名 Android APK**（`cv.opencelst.app`，分 ABI + `apksigner` 证书校验）、**未签名 iOS IPA**（`OpenCELST-iOS-unsigned.ipa`，`macos-latest` 构建，含麦克风权限）、**Windows x64 EXE**、**macOS Universal DMG**（`OpenCELST-macOS-Universal.dmg`，Apple Silicon + Intel 通用包）与**单文件 Linux x86_64 AppImage** 上传至 Actions Artifacts 及 GitHub Releases（`latest` 滚动更新）。

---

## 项目目录结构

```text
OpenCELST/
├── .github/workflows/
│   ├── build_release.yml     # 检查测试、Web 部署、APK/EXE 构建与 latest Release 发布
│   └── generate_paper.yml    # GitHub Actions 手动 AI 出卷并提交至 papers/
├── assets/
│   ├── audio/                # 内置试音、开场导语与 Part A/B/C 引导音频
│   ├── brand/                # 品牌 Logo、正方形 PNG、Windows ICO 与 OG 分享卡片
│   ├── fonts/                # 内置 NotoSansSC-Regular.otf 中文字体
│   └── papers/               # 内置 40 套 2016–2025 广东高考真题（*.json）与 index.json
├── docs/
│   ├── ARCHITECTURE.md       # 早期架构设计方案
│   ├── BRAND.md              # 品牌规范、配色与图标生成说明
│   ├── intro/                # 预留产品介绍落地页（部署至 /intro/）
│   ├── UI_PREVIEW.md         # 5 屏界面设计原型稿
│   └── ui-preview/           # 界面原型图
├── lib/
│   ├── core/
│   │   ├── ai/               # AI 实时出卷服务、Gemini 与 OpenAI 兼容客户端
│   │   ├── audio/            # 双轨内存录音、增益播放与视频源辅助
│   │   ├── auth/             # XfKeyPool 讯飞多账号密钥池与故障转移
│   │   ├── models/           # 试卷与考试成绩数据模型
│   │   ├── papers/           # 在线卷库加载与 .celst.zip 内存解压
│   │   └── xfyun/            # 讯飞签名、ISE/IAT/Spark 客户端与批量评分器
│   ├── ui/
│   │   ├── screens/          # 首页、试音、机考流程、成绩单 4 个页面
│   │   ├── theme/            # 配色与主题
│   │   └── widgets/          # 考试框架、实时波形与 Part A 视频播放组件
│   └── main.dart             # 应用入口与路由
├── papers/                   # 40 套 2016–2025 广东高考真题（real/*.json）与 index.json
├── server/                   # 可选 FastAPI 实时配音出卷后端与 VPS 部署脚本
├── test/                     # 核心单元测试与桌面/手机布局测试
├── tools/                    # AI 出卷、edge-tts 配音打包、签名/AppID 配置、Linux AppImage 与全平台图标脚本
└── pubspec.yaml
```

> 说明：`web/`、`android/`、`ios/`、`macos/`、`windows/`、`linux/` 平台脚手架目录不提交到仓库，由 CI 或本地调试时按需通过 `flutter create` 生成。

---

## 技术栈

- **客户端框架**：Flutter（Dart `>=3.5.0 <4.0.0`），原生 `StatefulWidget` 状态管理，内置 `NotoSansSC` 字体与考场引导音频
- **音频采集与播放**：`record`（16kHz / 16-bit / 单声道 PCM 流式采集 + 内存 WAV 封装）+ `audioplayers`
- **评测与 AI 接口**：讯飞语音评测 ISE（`/v2/open-ise`）、语音听写 IAT（`/v2/iat`，支持长语音静音平滑分段）、星辰 MaaS **Spark-X2.6-4B**（`https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions`，`Bearer ak-...` 鉴权），以及 Google Gemini 与 OpenAI 兼容接口（`web_socket_channel`、`http`、`crypto`、`http_parser`）
- **解析与本地存储**：`xml`、`archive`、`file_picker`、`shared_preferences`
- **出卷与配音工具链**：Python 3.12+、`edge-tts`（`en-GB-SoniaNeural` / `en-GB-RyanNeural` 英音男女双音色）+ `ffmpeg`（64kbps 单声道压制）、FastAPI + Uvicorn + Caddy（可选自建配音后端）
- **CI/CD 与托管**：GitHub Actions、GitHub Pages / Cloudflare Pages、GitHub Releases

---

## 快速开始

### 1. 配置 GitHub Secrets（可选）

前往仓库 **Settings → Secrets and variables → Actions**，按需配置以下 Secrets（均通过构建阶段 `--dart-define` 注入，不写入源码）：

| Secret 名称 | 用途 |
| --- | --- |
| `XF_KEY_POOL_B64` | 讯飞多账号密钥池 Base64（启用真实 ISE 朗读评测与 IAT 听写） |
| `SPARK_API_KEY` | 讯飞星辰 MaaS `ak-` 开头 API Key（启用 **Spark-X2.6-4B** 开放题判分与客户端兜底出卷，限时免费） |
| `SPARK_BASE_URL` / `SPARK_MODEL` | 可选，默认 `https://maas-api.cn-huabei-1.xf-yun.com/v2` 与 `Spark-X2.6-4B` |
| `GEMINI_API_KEY` | Google Gemini API Key（开放题判分与客户端实时出卷） |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI 兼容接口（如 DeepSeek、智谱 GLM，用于开放题判分、客户端实时出卷及 `generate_paper.yml` 工作流） |
| `AI_API_BASE_URL` / `AI_API_TOKEN` | 可选，自建实时配音出卷后端地址（如 `https://api.opencelst.cv`）与访问口令 |
| `CF_API_TOKEN` / `CF_ACCOUNT_ID` | 可选，同步将 Web 版部署至 Cloudflare Pages |

生成 `XF_KEY_POOL_B64` 的步骤：

1. 在讯飞开放平台创建应用，开通 **语音评测（流式版）** 与 **语音听写（流式版）**，并关闭 IP 白名单；在星辰 MaaS 平台获取 `ak-` 开头密钥填入 GitHub Secret `SPARK_API_KEY`（默认调用 **Spark-X2.6-4B**）。
2. 在本地准备 `keys.json`（**切勿提交到仓库**）：
   ```json
   [
     {
       "name": "Account1",
       "appId": "你的APPID",
       "apiKey": "你的APIKey",
       "apiSecret": "你的APISecret"
     }
   ]
   ```
3. 将 `keys.json` 转为单行 Base64 字符串填入 `XF_KEY_POOL_B64`：
   - **Linux**：`base64 -w 0 keys.json`
   - **macOS**：`base64 -i keys.json | tr -d '\n'`
   - **Windows PowerShell**：`[Convert]::ToBase64String([IO.File]::ReadAllBytes("keys.json"))`

### 2. 云端构建与部署

推送代码至 `main` 分支或在 Actions 页面手动触发 [build_release.yml](.github/workflows/build_release.yml) 后，会自动执行：

- **语法检查与测试**：`flutter analyze --no-fatal-infos` 与 `flutter test`。
- **Web 版部署**：打包 `build/web`（启用 `--no-web-resources-cdn` 与拷贝 `papers/`），发布至 GitHub Pages；若已配置 `CF_API_TOKEN` 与 `CF_ACCOUNT_ID`，还会同步部署至 Cloudflare Pages（`--base-href="/"`）。
- **原生安装包**：在 Actions Artifacts 中上传 `OpenCELST-Android-APK`（已正式签名）、`OpenCELST-iOS-IPA`（`OpenCELST-iOS-unsigned.ipa`，未签名需自签安装）、`OpenCELST-Windows-Installer`、`OpenCELST-macOS-DMG`（`OpenCELST-macOS-Universal.dmg`，Apple Silicon + Intel 通用包）与 `OpenCELST-Linux-AppImage`，并自动更新仓库 Releases 中的 `latest` 滚动版本（包含已签名分 ABI APK、`OpenCELST-iOS-unsigned.ipa`、单文件 Windows 安装包 `OpenCELST-Setup-x64.exe`、macOS 通用镜像 `OpenCELST-macOS-Universal.dmg` 与单文件 Linux 客户端 `OpenCELST-x86_64.AppImage`）。
- **macOS 通用安装包（Apple Silicon & Intel）**：从 Releases 下载 `OpenCELST-macOS-Universal.dmg`，双击打开并将 `OpenCELST.app` 拖入 `Applications` 目录。因未做 Apple Developer ID 公证，首次打开如提示「无法验证开发者」，可在 **系统设置 → 隐私与安全性 → 仍要打开** 中放行，或执行：
  ```bash
  xattr -cr /Applications/OpenCELST.app
  ```
- **Linux 单文件免配置运行**：支持主流 x86_64 发行版（Ubuntu 22.04/24.04、Debian 12+、Fedora、Arch/Manjaro、Linux Mint、Pop!_OS、openSUSE），已内置 `libmpv`、GStreamer 音频解码插件与兜底 `ffmpeg`，**只有一个文件、无需解压保留一堆文件**。从 Releases 下载 `OpenCELST-x86_64.AppImage` 后，右键属性勾选「允许作为程序执行」双击即可打开，或执行：
  ```bash
  chmod +x OpenCELST-x86_64.AppImage && ./OpenCELST-x86_64.AppImage
  ```

### 3. 本地开发与测试

因仓库不含平台脚手架，首次本地运行前需先生成目标平台目录（以 Web 为例）：

```bash
flutter create --platforms=web --org cv.opencelst --project-name opencelst .
rm -f test/widget_test.dart
flutter pub get
flutter analyze --no-fatal-infos
flutter test
flutter run -d chrome
```

> 注：Android 包名以及 iOS / macOS Bundle ID 统一为 **`cv.opencelst.app`**。生成 `android` / `ios` / `macos` 平台脚手架后运行 `python3 tools/configure_app_id.py --id cv.opencelst.app` 即可自动同步包名、部署目标、麦克风权限与 macOS 沙盒权限。

如需在本地调试时启用真实接口或指定原生端在线题库地址，可在 `flutter run` / `flutter build` 中附加 `--dart-define`：

```bash
flutter run -d chrome \
  --dart-define=XF_KEY_POOL_B64="..." \
  --dart-define=SPARK_API_KEY="ak-..." \
  --dart-define=SPARK_BASE_URL="https://maas-api.cn-huabei-1.xf-yun.com/v2" \
  --dart-define=SPARK_MODEL="Spark-X2.6-4B" \
  --dart-define=GEMINI_API_KEY="..." \
  --dart-define=LLM_BASE_URL="..." \
  --dart-define=LLM_API_KEY="..." \
  --dart-define=LLM_MODEL="..." \
  --dart-define=AI_API_BASE_URL="..." \
  --dart-define=AI_API_TOKEN="..." \
  --dart-define=ONLINE_PAPERS_BASE_URL="https://yuan0-o.github.io/OpenCELST/"
```

> 注：Web 端默认同源读取 `papers/index.json`；Android / Windows 原生端通过 `ONLINE_PAPERS_BASE_URL` 读取在线卷库（未指定时默认指向 `https://yuan0-o.github.io/OpenCELST/`）。

---

## 导入试卷 ZIP 格式规范（`.celst.zip`）

客户端首页「导入试卷」**仅支持 `.zip` / `.celst.zip` 压缩包**（UTF-8 编码），并在导入时自动进行完整结构与素材校验。只要按以下目录结构和字段命名打包上传，系统即可自动识别 **Part A 的视频/音频/文字/字幕** 以及 **Part B、Part C 的音频/文字与全部提示词**。

### 1. 压缩包目录结构（必须位于 ZIP 根目录）

```text
my-paper.celst.zip
├── manifest.json                 # 【必填】试卷元数据、全部文字、提示词与时间轴配置
├── video/
│   ├── partA.mp4                 # 【推荐】Part A 朗读视频（H.264/AAC MP4；缺省时退回纯文本模式）
│   └── partA.srt                 # 【可选】Part A 外挂 SRT 字幕（当 manifest 未填 subtitles 时自动解析）
└── audio/
    ├── partA.mp3                 # 【必填】Part A 示范朗读音频
    ├── partB_dialogue.mp3        # 【必填】Part B 双人对话音频（播放两遍）
    ├── partB_reply1.mp3          # 【必填】Part B 三问第 1 题电脑回答音频
    ├── partB_reply2.mp3          # 【必填】Part B 三问第 2 题电脑回答音频
    ├── partB_reply3.mp3          # 【必填】Part B 三问第 3 题电脑回答音频
    ├── partB_q1.mp3              # 【必填】Part B 五答第 1 题提问音频
    ├── partB_q2.mp3              # 【必填】Part B 五答第 2 题提问音频
    ├── partB_q3.mp3              # 【必填】Part B 五答第 3 题提问音频
    ├── partB_q4.mp3              # 【必填】Part B 五答第 4 题提问音频
    ├── partB_q5.mp3              # 【必填】Part B 五答第 5 题提问音频
    └── partC_story.mp3           # 【必填】Part C 故事独白音频（播放两遍，建议约 60 秒）
```

> 音频建议使用 MP3（单声道、64kbps、24kHz），所有文字与 JSON 文件须为 **UTF-8** 编码。若 ZIP 内存在 `video/partA.mp4` 或 `video/partA.srt`（也支持 `subtitles/partA.srt`），即使未在 `manifest.json` 中显式填写路径，系统也会自动绑定与解析。

### 2. `manifest.json` 完整示例

```json
{
  "schemaVersion": 1,
  "id": "my-paper-001",
  "title": "自定义模拟卷 · 校园环保",
  "description": "可选的试卷说明",
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "audio/partA.mp3",
    "videoAsset": "video/partA.mp4",
    "burnedInSubtitles": false,
    "subtitles": [
      { "startMs": 0, "endMs": 4200, "text": "First sentence shown on screen." },
      { "startMs": 5500, "endMs": 9800, "text": "Second sentence shown on screen." }
    ],
    "text": "95 to 115 words English passage without any parentheses or brackets.",
    "highlightSentence": "First sentence shown on screen.",
    "prepareSec": 60,
    "recordSec": 59
  },
  "partB": {
    "title": "Part B Role Play（角色扮演）",
    "fullScore": 16,
    "scenarioZh": "角色：你是学生李华。任务：（1）向外国同学 Tom 询问……；（2）回答电脑的 5 个提问。",
    "vocabHints": ["recycle（回收利用）", "volunteer（志愿者）"],
    "dialogueAudio": "audio/partB_dialogue.mp3",
    "dialogueTranscript": "F: Hi Tom...\nM: Hello Li Hua...",
    "threeQuestions": [
      {
        "promptZh": "你们是什么时候举办这个活动的？",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["when", "hold", "event"],
        "references": ["When did you hold the event?"],
        "computerReplyAudio": "audio/partB_reply1.mp3",
        "computerReplyTranscript": "We held it last Saturday morning."
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "audio/partB_q1.mp3",
        "questionEn": "When did they hold the event?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["last Saturday morning"],
        "references": ["Last Saturday morning."]
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：2～3 句中文交代主角、起因、转折与结局。",
    "keywords": [
      { "en": "recycle", "zh": "回收" },
      { "en": "poster", "zh": "海报" },
      { "en": "encourage", "zh": "鼓励" },
      { "en": "teamwork", "zh": "团队合作" },
      { "en": "proud", "zh": "自豪的" }
    ],
    "storyAudio": "audio/partC_story.mp3",
    "storyTranscript": "145 to 165 words English story monologue without parentheses or brackets.",
    "playCount": 2,
    "prepareSec": 60,
    "recordSec": 120,
    "keyPoints": [
      "Core scoring point 1",
      "Core scoring point 2"
    ],
    "sampleAnswer": "Third-person retelling sample answer."
  }
}
```

### 3. 必填字段与强校验规则

| 模块 | 关键字段 / 文件 | 校验要求 |
| --- | --- | --- |
| 顶层 | `id`、`title` | 均必填且非空字符串；压缩包必须为合法 `.zip`（`PK` 文件头） |
| Part A | `modelAudio`、`text` | `audio/partA.mp3` 须存在且非空；`text` 非空且**禁止出现** `()` `[]`；建议总词数 **95～115 词** |
| Part A 视频字幕 | `videoAsset`、`subtitles` / `partA.srt` | 若指定 `videoAsset` 则文件必须存在且非空；字幕每条须满足 `0 <= startMs <= endMs` 且 `text` 非空 |
| Part B 情景 | `scenarioZh`、`dialogueAudio` | 中文情景提示词非空；`audio/partB_dialogue.mp3` 须存在且非空；`vocabHints` 可选 |
| Part B 三问 | `threeQuestions` | **必须正好 3 题**；每题 `promptZh`、`computerReplyTranscript` 非空，且 `audio/partB_reply1~3.mp3` 存在 |
| Part B 五答 | `fiveAnswers` | **必须正好 5 题**；每题 `questionEn` 非空，且 `audio/partB_q1~5.mp3` 存在 |
| Part C | `storyHintZh`、`keywords`、`storyAudio`、`storyTranscript`、`keyPoints` | 全部必填且非空；`storyTranscript` **禁止出现** `()` `[]`；两遍听音各 1 分钟，默认 `prepareSec: 60`、`recordSec: 120` |

### 4. 本地打包与校验命令

```bash
# 在包含 manifest.json、audio/、video/ 的目录内打包（确保 manifest.json 在 zip 根目录）
zip -r my-paper.celst.zip manifest.json audio/ video/

# 使用项目自带脚本提前校验
python tools/validate_pack.py my-paper.celst.zip
```

---

## AI 出卷与配音

项目提供三种出卷与配音方式：

1. **客户端首页「AI 生成新卷」**：选择难度（`基础入门` / `标准实战` / `进阶突破` / `极限挑战`），系统自动**随机抓取 Part A 视频素材并据画面编写 95～115 词字幕**及随机主题（不支持用户指定主题），按 **自建配音后端 → Gemini → OpenAI 兼容接口 → 星火 Spark-X2.6-4B** 顺序容灾生成；生成完成后自动填入首页「选择在线试卷」框内。
2. **GitHub Actions 手动出卷**：在 Actions 页手动触发 [generate_paper.yml](.github/workflows/generate_paper.yml)，填入主题（`topic`）和试卷 ID（`paper_id`），自动调用 OpenAI 兼容接口生成剧本、使用 `edge-tts` + `ffmpeg` 合成配音、校验并提交到 `papers/`（建议在非 `main` 分支触发后通过 PR 合并回 `main`）。
3. **本地命令行 / 自建配音服务**：
   - 安装依赖（需系统已安装 `ffmpeg`）：`pip install -r tools/requirements.txt`
   - 设置环境变量 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 后依次运行：
     ```bash
     python tools/ai_paper_generator.py --topic "校园环保" --id celst-ai-004 --out work/celst-ai-004
     python tools/tts_packager.py --in work/celst-ai-004 --topic "校园环保"
     python tools/validate_pack.py papers/celst-ai-004.celst.zip
     ```
   - 如需为客户端提供 15～30 秒实时带配音出卷接口，可参考 [server/DEPLOY_LA_VPS.md](server/DEPLOY_LA_VPS.md) 一键部署 `server/app.py`（FastAPI + `edge-tts` + Caddy）。

---

## 当前进展与路线图

- [x] **全平台（6 端）自动化构建与滚动发布**：Web（GitHub Pages / 可选 Cloudflare Pages）、Android APK、iOS 未签名 IPA、Windows x64 EXE、macOS Universal DMG、Linux x86_64 AppImage
- [x] **全真机考流程与极简响应式 UI**：桌面横屏与手机竖屏适配、试音与开场引导音频、Part B 逐题作答/盲听、Part C 梗概与关键词常驻
- [x] **考后批量评分与诊断成绩单**：讯飞 ISE/IAT 与 Gemini / OpenAI 兼容 / 星火 Spark-X2.6-4B 多引擎回退、错词回放、失败单项重试
- [x] **多账号密钥池与自动切换**：支持 `11200` / `11201` / 并发限流自动冷却重推与本地演示模式兜底
- [x] **AI 出卷工具链与内置题库**：完成本地脚本、CI 工作流、可选 FastAPI 实时配音服务，内置 40 套 2016–2025 广东高考真题（见 [papers/index.json](papers/index.json) 与 `assets/papers/`）
- [ ] **轻量账号系统与跨端同步**：成绩记录与错词本跨设备同步（控制流与音频流分离）
- [ ] **扩充在线题库与专项训练模式**：持续增加模拟卷与分题型强化练习

---

## 相关文档

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：早期架构设计方案
- [docs/UI_PREVIEW.md](docs/UI_PREVIEW.md)：界面设计原型稿
- [server/DEPLOY_LA_VPS.md](server/DEPLOY_LA_VPS.md)：自建实时配音出卷后端部署教程

> 提示：上述设计文档部分内容早于当前代码实现，实际依赖、目录结构与行为细节请以当前源码与本 README 为准。

---

## 合规与免责声明

- 本项目为独立开发的非营利性开源英语听说学习与模拟训练工具，与任何商业软件或官方考试机构无隶属关系。
- 公开仓库**不包含**任何第三方 API 密钥、受版权保护的商业软件提取内容或未授权真题音视频；使用者请自行准备合法授权的模拟练习素材及官方 API 凭证。
- 模拟评分结果仅供日常学习与练习参考，不代表正式考试成绩。
- 请勿在公开仓库或公开分享的构建产物中暴露个人实名 API 凭证。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源，允许在保留版权与许可声明的前提下自由使用、修改与分发。
