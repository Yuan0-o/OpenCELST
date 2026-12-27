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
  <a href="https://download.opencelst.cv">下载客户端</a>
</p>

**OpenCELST**（包名 / Bundle ID **`cv.opencelst.app`**）是一个面向广东高考英语听说考试（CELST）的开源人机对话模拟与日常听说训练项目，基于 **MIT License** 开源。项目采用 **Flutter** 单代码库构建，跨 **Web / Android / iOS / Windows / macOS（Universal DMG）/ Linux（单文件 AppImage）** 全平台运行，配合 **GitHub Actions** 云端自动构建发布与 **Python AI 出卷配音工具链**，无需在本地安装重型编译器。

---

## 核心特性

- **全真 CELST 机考与极简响应式界面**
  - 自适应桌面横屏与手机竖屏布局，前端界面保持极简。
  - **首页选卷与 AI 出卷**：支持按年份筛选并下拉选择内置题库（内置 **40 套 2016–2025 广东高考真题** `2016-A`～`2025-E`）、严格导入符合规范的 `.zip`  试卷包，以及「AI 生成新卷」（支持 **基础入门 / 标准实战 / 进阶突破 / 极限挑战** 难度选择，系统**随机抓取 Part A 视频素材并据画面编写 95～115 词字幕**与随机主题。
  - **40 套真题内置托管与 Part A 视频兼容**：40 套真题 JSON 索引与题目文本已直接内置于 `assets/papers/`（同时镜像于 `papers/real/` 与 `papers/index.json`），客户端启动即可离线加载全部 40 套真题目录与题目，**不依赖旧版示例卷**。Part A **不内嵌 B 站视频二进制**，仅保留统一视频源描述（`videoSource`）、B 站出处元数据（`sourceBvid` / `sourcePage` / `sourceUrl`）与精确分段 `videoTimeline`：原生端按需流式播放并自动缓存至本地临时目录供第 4 步消音跟读复用；若离线或远端受阻超过 6 秒，自动无缝降级为 **16:9 毫秒级字幕时间轴同步舞台**，完整兼容 `aIntro → aListen → aPrep → aRecord` 四步流程。
  - **独立设备试音页**：进入后停顿 **1.5 秒** 再自动播放中英试音音频（`assets/audio/soundcheck.mp3`），放音音量与录音音量均采用 **36 dB 感知线性对数曲线**（Web 端用户音量置于压缩限幅器之后，native libmpv 抵消立方曲线），拖动 **0%～100%** 进度条体感均匀；试音录音固定 **10 秒倒计时自动结束**（不支持手动停止，可点击「跳过试音」直接进入考试）。
  - **完整机考流程（1:1 还原广东高考 CELST）**：开场导语（`assets/audio/exam_intro.mp3`，页面清爽无底部进度条）→ **Part A 模仿朗读（20 分**：题型说明 → 看视频原声 → 准备指令 + 60 秒练读 → 再听指令 + 5 秒倒计时 + 原声 → 录音指令 + 5 秒倒计时 + 滴声消音跟读录音）→ **Part B 角色扮演（16 分**：题型说明 → 30 秒情景阅读 + 叠加红色大数字 3-2-1 → 对话 1 遍 → 三问说明 → 3×[20 秒准备 + 滴声 10 秒提问 + 电脑回答 2 遍（间隔 2.7 秒）] → 五答说明 → 5×[引导语 + 2.7 秒停顿 + 提问 1 遍 + 10 秒准备 + 滴声 10 秒作答]）→ **Part C 故事复述（24 分**：题型说明 → 15 秒看梗概与关键词 → 故事第 1 遍 → 5 秒倒计时 → 故事第 2 遍 → 60 秒准备 → 复述指令 + 5 秒倒计时 + 滴声 120 秒复述）。
- **考后统一批量评分与诊断成绩单**
  - 考中录音全程暂存于内存（零 `dart:io File` 依赖，规避考中网络抖动），交卷后统一并发上传评分。
  - 按广东高考规则 `round(卷面 60 分 ÷ 3)` 折算为 **20 分制**：
    - **Part A**：准确度 / 流利度 / 完整度三维评分、红黄绿逐词着色、错词音素提示与切片回放、个人录音与示范原音对比。
    - **Part B / C**：语音转写文本、核心要点命中/遗漏诊断与参考答案对比。
  - 某题上传评分失败时录音仍保留在本地内存中，可在成绩单页面直接点击「重新上传评分」重试。
- **多账号密钥池与多引擎自动容灾**
  - 源码仓库 **0 明文密钥**，所有凭证在构建阶段通过 **GitHub Secrets / `--dart-define`** 注入。
  - `XfKeyPool` 支持讯飞多账号轮询：遇到 `11200`（总额度耗尽/未授权）、`11201`（当日上限）或 `10114` / `11202` / `11203`（并发或 QPS 限流）时自动冷却并切换下一可用账号，无缝重推内存音频。
  - 开放题判分与 AI 出卷统一按 **讯飞星火 spark-x2.6-4b（主）→ CoArena（备）→ Gemini（后）** 顺序自动回退。
  - 未配置评测凭证时，自动回退为本地演示评分模式，完整体验全部机考与回放流程。
- **标准化题库包 `.zip`（Schema v3，兼容 v1/v2）与 AI 出卷体系**
  - 单文件 zip（根目录 `manifest.json` + `media/` 媒体目录，详见 [`docs/PAPER_PACK_SPEC.md`](docs/PAPER_PACK_SPEC.md)），三端内存中直接解压导入，同时向后兼容旧版 `audio/` / `video/` 目录布局。
  - 支持客户端实时 AI 出卷、GitHub Actions 手动出卷、本地 Python 脚本出卷与可选 FastAPI 实时配音后端。
- **全平台云端自动构建与发布**
  - 推送 `main` 分支后自动运行 `flutter analyze` 与 `flutter test`，自动部署 Web 至 Cloudflare Pages，并编译**正式签名 Android APK**（`cv.opencelst.app`，分 ABI + `apksigner` 证书校验）、**未签名 iOS IPA**（`OpenCELST-iOS-unsigned.ipa`，`macos-latest` 构建，含麦克风权限）、**Windows x64 EXE**、**macOS Universal DMG**（`OpenCELST-macOS-Universal.dmg`，Apple Silicon + Intel 通用包）与**单文件 Linux x86_64 AppImage** 上传至 Actions Artifacts 及 GitHub Releases（`latest` 滚动更新）。

---

## 技术栈

- **客户端框架**：Flutter（Dart `>=3.5.0 <4.0.0`），原生 `StatefulWidget` 状态管理，字体、品牌图片与考场引导音频托管于独立**私有**资源仓库 [`Yuan0-o/OpenCELST-resources`](https://github.com/Yuan0-o/OpenCELST-resources)（CI 通过 Secret `OPENCELST_RESOURCES_TOKEN` 自动拉取，本地运行 `OPENCELST_RESOURCES_TOKEN=... python3 tools/fetch_resources.py --groups app,server` 或使用 `--source-dir` 获取）
- **音频采集与播放**：`record`（16kHz / 16-bit / 单声道 PCM 流式采集 + 内存 WAV 封装）+ `audioplayers`
- **评测与 AI 接口**：讯飞语音评测 ISE（`/v2/open-ise`）、语音听写 IAT（`/v2/iat`，支持长语音静音平滑分段）、星辰 MaaS **spark-x2.6-4b**（`https://maas-api.cn-huabei-1.xf-yun.com/v2/chat/completions`，`Bearer ak-...` 鉴权），以及 CoArena、Google Gemini 与 OpenAI 兼容接口（`web_socket_channel`、`http`、`crypto`、`http_parser`）
- **解析与本地存储**：`xml`、`archive`、`file_picker`、`shared_preferences`
- **出卷与配音工具链**：Python 3.12+、`edge-tts`（`en-GB-SoniaNeural` / `en-GB-RyanNeural` 英音男女双音色）+ `ffmpeg`（64kbps 单声道压制）、FastAPI + Uvicorn + Caddy（可选自建配音后端）
- **CI/CD 与托管**：GitHub Actions、Cloudflare Pages、GitHub Releases

---

## 导入试卷 ZIP 格式规范（Schema v3，`.zip`）

客户端首页「导入试卷」**仅支持 `.zip` 压缩包**（UTF-8 编码），并在导入时自动进行完整结构与素材校验。完整字段与 `flow`/`prompts` 自定义规范见 [`docs/PAPER_PACK_SPEC.md`](docs/PAPER_PACK_SPEC.md)（同时完整兼容旧版 Schema v1/v2 的 `audio/` 与 `video/` 布局）。

### 1. 压缩包目录结构（Schema v3，位于 ZIP 根目录）

```text
my-paper.zip
├── manifest.json                 # 【必填】试卷元数据、题目文本、flow 流程参数与媒体索引
└── media/
    ├── partA/
    │   ├── video.mp4             # 【可选/推荐】Part A 朗读视频（H.264/AAC MP4）
    │   ├── audio.mp3             # 【条件必填】Part A 示范朗读音频（已内嵌 video.mp4 时可省略）
    │   └── subtitles.srt         # 【可选】Part A 外挂 SRT/VTT 字幕（自动解析）
    ├── partB/
    │   ├── dialogue.mp3          # 【必填】Part B 双人对话音频（播放 1 遍）
    │   ├── reply1.mp3            # 【必填】三问第 1 题电脑回答音频（考试中播放 2 遍，间隔 2.7 秒）
    │   ├── reply2.mp3            # 【必填】三问第 2 题电脑回答音频
    │   ├── reply3.mp3            # 【必填】三问第 3 题电脑回答音频
    │   ├── question1.mp3         # 【必填】五答第 1 题提问音频（仅题目本体，播 1 遍）
    │   ├── question2.mp3         # 【必填】五答第 2 题提问音频
    │   ├── question3.mp3         # 【必填】五答第 3 题提问音频
    │   ├── question4.mp3         # 【必填】五答第 4 题提问音频
    │   └── question5.mp3         # 【必填】五答第 5 题提问音频
    ├── partC/
    │   └── story.mp3             # 【必填】Part C 故事独白音频（考试中播放 2 遍，间隔 5 秒）
    └── prompts/                  # 【可选】覆盖内置系统引导语音频（通过 manifest.prompts 映射）
        └── *.mp3
```

> 音频建议使用 MP3（单声道、64kbps、24kHz），所有文字与 JSON 文件须为 **UTF-8** 编码。若 ZIP 内存在 `media/partA/video.mp4` 或 `media/partA/subtitles.srt`（兼容旧版 `video/partA.mp4`、`video/partA.srt`、`subtitles/partA.srt`），即使未在 `manifest.json` 中显式填写路径，系统也会自动绑定与解析。

### 2. `manifest.json` 完整示例（Schema v3）

```json
{
  "schemaVersion": 3,
  "id": "my-paper-001",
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
    "partBReplyGapMs": 2700,
    "partBAnsLeadPauseMs": 2700,
    "partBAnsPlayCount": 1,
    "partBAnsPrepSec": 10,
    "partBAnsRecordSec": 10,
    "partCSynopsisReadSec": 15,
    "partCInterPlayGapSec": 5,
    "partCPrepSec": 60,
    "partCRetellCountdownSec": 5,
    "partCRecordSec": 120
  },
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "media/partA/audio.mp3",
    "videoAsset": "media/partA/video.mp4",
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
        "computerReplyTranscript": "We held it last Saturday morning."
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "media/partB/question1.mp3",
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
| 顶层 | `id`、`title`、`schemaVersion` | 均必填且非空；`schemaVersion` 支持 `1` / `2` / `3`；压缩包必须为合法 `.zip`（`PK` 文件头） |
| 流程/引导 | `flow`、`prompts` | 可选；`flow` 数值须为有限非负数；`prompts` 指向的音频须真实存在且 > 1KB |
| Part A | `modelAudio`、`text` | v3 内嵌 `videoAsset` 时可省略 `modelAudio`；`text` 非空且**禁止出现** `()` `[]` |
| Part A 视频字幕 | `videoAsset`、`subtitles` / `subtitles.srt` | 若指定 `videoAsset` 则文件必须存在且 > 10KB；字幕须满足 `0 <= startMs <= endMs` 且 `text` 非空 |
| Part B 情景 | `scenarioZh`、`dialogueAudio` | 中文情景提示词非空；对话音频须存在且 > 1KB；`dialoguePlayCount` 为 `1` 或 `2`（默认 `1`） |
| Part B 三问 | `threeQuestions` | **必须正好 3 题**；每题 `promptZh`、`computerReplyTranscript` 非空且对应回答音频存在 |
| Part B 五答 | `fiveAnswers` | **必须正好 5 题**；每题 `questionEn` 非空且对应提问音频存在 |
| Part C | `storyHintZh`、`keywords`、`storyAudio`、`storyTranscript`、`keyPoints` | 全部必填且非空；`storyTranscript` **禁止出现** `()` `[]`；默认 `prepareSec: 60`、`recordSec: 120` |

### 4. 本地打包与校验命令

```bash
# 在包含 manifest.json、media/ 的目录内打包（确保 manifest.json 在 zip 根目录）
zip -r my-paper.zip manifest.json media/

# 使用项目自带脚本提前校验
python3 tools/validate_pack.py my-paper.zip
```

---

## AI 出卷与配音

项目提供三种出卷与配音方式：

1. **客户端首页「AI 生成新卷」**：选择难度（`基础入门` / `标准实战` / `进阶突破` / `极限挑战`），系统自动**随机抓取 Part A 视频素材并据画面编写 95～115 词字幕**及随机主题（不支持用户指定主题），按 **自建配音后端（星火 spark-x2.6-4b → CoArena → Gemini）→ 本地星火 spark-x2.6-4b → Gemini → OpenAI 兼容接口** 顺序容灾生成；生成完成后自动填入首页「选择在线试卷」框内。
2. **GitHub Actions 手动出卷**：在 Actions 页手动触发 [generate_paper.yml](.github/workflows/generate_paper.yml)，填入主题（`topic`）和试卷 ID（`paper_id`），自动调用 OpenAI 兼容接口生成剧本、使用 `edge-tts` + `ffmpeg` 合成配音、校验并提交到 `papers/`（建议在非 `main` 分支触发后通过 PR 合并回 `main`）。
3. **本地命令行 / 自建配音服务**：
   - 安装依赖（需系统已安装 `ffmpeg`）：`pip install -r tools/requirements.txt`
   - 设置环境变量 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 后依次运行：
     ```bash
     python tools/ai_paper_generator.py --topic "校园环保" --id celst-ai-004 --out work/celst-ai-004
     python tools/tts_packager.py --in work/celst-ai-004 --topic "校园环保"
     python tools/validate_pack.py papers/celst-ai-004.zip
     ```
   - 如需为客户端提供 15～30 秒实时带配音出卷接口，可参考 [server/DEPLOY_LA_VPS.md](server/DEPLOY_LA_VPS.md) 一键部署 `server/app.py`（FastAPI + `edge-tts` + Caddy）。

---

## 合规与免责声明

- 本项目为独立开发的非营利性开源英语听说学习与模拟训练工具，与任何商业软件或官方考试机构无隶属关系。
- 公开仓库**不包含**任何第三方 API 密钥、受版权保护的商业软件提取内容或未授权真题音视频；使用者请自行准备合法授权的模拟练习素材及官方 API 凭证。
- 模拟评分结果仅供日常学习与练习参考，不代表正式考试成绩。
- 请勿在公开仓库或公开分享的构建产物中暴露个人实名 API 凭证。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源，允许在保留版权与许可声明的前提下自由使用、修改与分发。
