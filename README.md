# OpenCELST

> 开源版广东高考英语听说（CELST）全真模拟与训练系统

**OpenCELST** 是一个面向广东高考英语听说考试（CELST）的开源人机对话模拟与日常听说训练项目，基于 **MIT License** 开源。项目采用 **Flutter** 单代码库构建，跨 **Web / Android / Windows** 三端运行，配合 **GitHub Actions** 云端自动构建发布与 **Python AI 出卷配音工具链**，无需在本地安装重型编译器。

---

## 核心特性

- **全真 CELST 机考与极简响应式界面**
  - 自适应桌面横屏与手机竖屏布局，前端界面保持极简，不暴露 API 配置项。
  - **首页选卷与 AI 出卷**：支持下拉选择在线模拟卷（仓库内置 3 套 AI 模拟卷 `celst-ai-001`～`celst-ai-003`）、导入本地 `.celst.zip`，以及「AI 生成新卷」（支持 **基础巩固 / 高考标准 / 拔高冲刺** 难度选择与自定义/快捷主题）。
  - **独立设备试音页**：自动播放中英试音音频（`assets/audio/soundcheck.mp3`），支持实时绿色波形录音、录音回放与音量调节。
  - **完整机考流程**：开场导语（`assets/audio/exam_intro.mp3`）→ **Part A 模仿朗读（20 分）** → **Part B 角色扮演（16 分**：听两遍对话 → 三问逐题作答 → 五答逐题盲听）→ **Part C 故事复述（24 分**：中文梗概与 5 个关键词常驻 → 听两遍独白 → 60 秒准备 → 复述）。
- **考后统一批量评分与诊断成绩单**
  - 考中录音全程暂存于内存（零 `dart:io File` 依赖，规避考中网络抖动），交卷后统一并发上传评分。
  - 按广东高考规则 `round(卷面 60 分 ÷ 3)` 折算为 **20 分制**：
    - **Part A**：准确度 / 流利度 / 完整度三维评分、红黄绿逐词着色、错词音素提示与切片回放、个人录音与示范原音对比。
    - **Part B / C**：语音转写文本、核心要点命中/遗漏诊断与参考答案对比。
  - 某题上传评分失败时录音仍保留在本地内存中，可在成绩单页面直接点击「重新上传评分」重试。
- **多账号密钥池与多引擎自动容灾**
  - 源码仓库 **0 明文密钥**，所有凭证在构建阶段通过 **GitHub Secrets / `--dart-define`** 注入。
  - `XfKeyPool` 支持讯飞多账号轮询：遇到 `11200`（总额度耗尽/未授权）、`11201`（当日上限）或 `10114` / `11202` / `11203`（并发或 QPS 限流）时自动冷却并切换下一可用账号，无缝重推内存音频。
  - 开放题判分按 **Gemini → OpenAI 兼容接口 → 讯飞星火 Lite** 顺序自动回退。
  - 未配置评测凭证时，自动回退为本地演示评分模式，完整体验全部机考与回放流程。
- **标准化题库包 `.celst.zip` 与 AI 出卷体系**
  - 单文件 zip（根目录 `manifest.json` + `audio/*.mp3`），三端内存中直接解压导入。
  - 支持客户端实时 AI 出卷、GitHub Actions 手动出卷、本地 Python 脚本出卷与可选 FastAPI 实时配音后端。
- **三端云端自动构建与发布**
  - 推送 `main` 分支后自动运行 `flutter analyze` 与 `flutter test`，自动发布 Web 至 GitHub Pages（配置 Cloudflare Secrets 后同步部署 Cloudflare Pages），并编译原生 Android APK（分 ABI）与 Windows x64 EXE 上传至 Actions Artifacts 及 GitHub Releases（`latest` 滚动更新）。

---

## 项目目录结构

```text
OpenCELST/
├── .github/workflows/
│   ├── build_release.yml     # 检查测试、Web 部署、APK/EXE 构建与 latest Release 发布
│   └── generate_paper.yml    # GitHub Actions 手动 AI 出卷并提交至 papers/
├── assets/
│   ├── audio/                # 内置试音音频 soundcheck.mp3 与开场导语 exam_intro.mp3
│   └── fonts/                # 内置 NotoSansSC-Regular.otf 中文字体
├── docs/
│   ├── ARCHITECTURE.md       # 早期架构设计方案
│   ├── UI_PREVIEW.md         # 5 屏界面设计原型稿
│   └── ui-preview/           # 界面原型图
├── lib/
│   ├── core/
│   │   ├── ai/               # AI 实时出卷服务、Gemini 与 OpenAI 兼容客户端
│   │   ├── audio/            # 双轨内存录音与 PCM/WAV 工具
│   │   ├── auth/             # XfKeyPool 讯飞多账号密钥池与故障转移
│   │   ├── models/           # 试卷与考试成绩数据模型
│   │   ├── papers/           # 在线卷库加载与 .celst.zip 内存解压
│   │   └── xfyun/            # 讯飞签名、ISE/IAT/Spark 客户端与批量评分器
│   ├── ui/
│   │   ├── screens/          # 首页、试音、机考流程、成绩单 4 个页面
│   │   ├── theme/            # 配色与主题
│   │   └── widgets/          # 通用考试框架与实时波形组件
│   └── main.dart             # 应用入口与路由
├── papers/                   # 内置 3 套 AI 模拟卷（celst-ai-001~003）与 index.json
├── server/                   # 可选 FastAPI 实时配音出卷后端与 VPS 部署脚本
├── test/                     # 核心单元测试与桌面/手机布局测试
├── tools/                    # AI 出卷、edge-tts 配音打包与题包校验脚本
└── pubspec.yaml
```

> 说明：`web/`、`android/`、`windows/` 平台脚手架目录不提交到仓库，由 CI 或本地调试时按需通过 `flutter create` 生成。

---

## 技术栈

- **客户端框架**：Flutter（Dart `>=3.5.0 <4.0.0`），原生 `StatefulWidget` 状态管理，内置 `NotoSansSC` 字体与考场引导音频
- **音频采集与播放**：`record`（16kHz / 16-bit / 单声道 PCM 流式采集 + 内存 WAV 封装）+ `audioplayers`
- **评测与 AI 接口**：讯飞语音评测 ISE（`/v2/open-ise`）、语音听写 IAT（`/v2/iat`，支持长语音静音平滑分段）、星火 Lite（`/v1.1/chat`），以及 Google Gemini 与 OpenAI 兼容接口（`web_socket_channel`、`http`、`crypto`、`http_parser`）
- **解析与本地存储**：`xml`、`archive`、`file_picker`、`shared_preferences`
- **出卷与配音工具链**：Python 3.12+、`edge-tts`（`en-GB-SoniaNeural` / `en-GB-RyanNeural` 英音男女双音色）+ `ffmpeg`（64kbps 单声道压制）、FastAPI + Uvicorn + Caddy（可选自建配音后端）
- **CI/CD 与托管**：GitHub Actions、GitHub Pages / Cloudflare Pages、GitHub Releases

---

## 快速开始

### 1. 配置 GitHub Secrets（可选）

前往仓库 **Settings → Secrets and variables → Actions**，按需配置以下 Secrets（均通过构建阶段 `--dart-define` 注入，不写入源码）：

| Secret 名称 | 用途 |
| --- | --- |
| `XF_KEY_POOL_B64` | 讯飞多账号密钥池 Base64（启用真实 ISE 朗读评测、IAT 听写与星火 Lite 判分/出卷） |
| `GEMINI_API_KEY` | Google Gemini API Key（开放题判分与客户端实时出卷） |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | OpenAI 兼容接口（如 DeepSeek、智谱 GLM，用于开放题判分、客户端实时出卷及 `generate_paper.yml` 工作流） |
| `AI_API_BASE_URL` / `AI_API_TOKEN` | 可选，自建实时配音出卷后端地址（如 `https://api.opencelst.cv`）与访问口令 |
| `CF_API_TOKEN` / `CF_ACCOUNT_ID` | 可选，同步将 Web 版部署至 Cloudflare Pages |

生成 `XF_KEY_POOL_B64` 的步骤：

1. 在讯飞开放平台创建应用，开通 **语音评测（流式版）**、**语音听写（流式版）** 与 **Spark Lite**，并关闭 IP 白名单。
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
- **原生安装包**：在 Actions Artifacts 中上传 `OpenCELST-Android-APK` 与 `OpenCELST-Windows-Installer`，并自动更新仓库 Releases 中的 `latest` 滚动版本（包含分 ABI APK 与单文件 Windows 安装包 `OpenCELST-Setup-x64.exe`）。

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

> 注：Android 包名与 iOS Bundle ID 统一为 **`cv.opencelst.app`**。生成 `android` / `ios` 平台脚手架后运行 `python3 tools/configure_app_id.py --id cv.opencelst.app` 即可自动同步。

如需在本地调试时启用真实接口或指定原生端在线题库地址，可在 `flutter run` / `flutter build` 中附加 `--dart-define`：

```bash
flutter run -d chrome \
  --dart-define=XF_KEY_POOL_B64="..." \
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

## AI 出卷与配音

项目提供三种出卷与配音方式：

1. **客户端首页「AI 生成新卷」**：选择难度（`基础巩固` / `高考标准` / `拔高冲刺`）并输入可选主题，客户端按 **自建配音后端 → Gemini → OpenAI 兼容接口 → 星火 Lite** 顺序自动容灾生成。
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

- [x] **三端自动化构建与滚动发布**：Web（GitHub Pages / 可选 Cloudflare Pages）、Android APK、Windows x64 EXE
- [x] **全真机考流程与极简响应式 UI**：桌面横屏与手机竖屏适配、试音与开场引导音频、Part B 逐题作答/盲听、Part C 梗概与关键词常驻
- [x] **考后批量评分与诊断成绩单**：讯飞 ISE/IAT 与 Gemini / OpenAI 兼容 / 星火 Lite 多引擎回退、错词回放、失败单项重试
- [x] **多账号密钥池与自动切换**：支持 `11200` / `11201` / 并发限流自动冷却重推与本地演示模式兜底
- [x] **AI 出卷工具链与内置题库**：完成本地脚本、CI 工作流、可选 FastAPI 实时配音服务，内置 3 套模拟卷（见 [papers/index.json](papers/index.json)）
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
