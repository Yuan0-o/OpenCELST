# OpenCELST

> 开源版广东高考英语听说（CELST）全真模拟与训练系统

**OpenCELST** 是一个面向广东高考英语听说考试（CELST）的开源人机对话模拟与日常听说训练项目，基于 **MIT License** 开源。项目采用 **Flutter** 单代码库构建，配合 **GitHub Actions** 自动产出 **Web 网页版**、**Windows EXE** 与 **Android APK**，无需在低配本地电脑安装重型编译器。

---

## 核心特性

- **1:1 复刻广东高考 CELST 机考流程**
  - **考前登录与设备试音**：考号确认、耳机播放原音测试、麦克风实时音量波形与录音回放试听。
  - **Part A 模仿朗读（20 分）**：原声视频/音频 + 同步字幕 → 60 秒准备 → “嘀”声后正式朗读录音。
  - **Part B 角色扮演（16 分）**：按现行考纲直接听两遍对话录音 → **三问**（中文提示、20 秒准备、10 秒提问、播放电脑回答）→ **五答**（盲听电脑提问、10 秒准备、10 秒作答）。
  - **Part C 故事复述（24 分）**：中文梗概与关键词提示全程常驻 → 听两遍独白 → 60 秒准备 → 约 110~120 秒正式复述。
  - **考后诊断成绩单**：按广东高考规则 `round(卷面 60 分 ÷ 3)` 折算为 **20 分制**，支持 Part A 红黄绿逐词着色与错词回放、Part B/C 转写稿与要点诊断。
- **跨三端云端构建（零本地重编译）**
  - **Web 网页版**：优先开发与验收，支持绑定自定义域名（HTTPS 录音）及 `--no-web-resources-cdn` 离线资源打包。
  - **Windows EXE / Android APK**：通过 GitHub Actions 云端自动编译发布，同一套内存级音频与题库代码三端通用。
- **多账号密钥池与无感自动切换**
  - 源码仓库 **0 明文密钥**，通过 **GitHub Secrets (`XF_KEY_POOL_B64`)** 在构建阶段注入讯飞评测（ISE）、听写（IAT）与星火大模型（Spark Lite）统一凭证池。
  - 当任一账号触发额度耗尽（`11200` / `11201`）或并发限制时，自动切换至下一可用账号并重推内存音频，尽量减少评测中断。
- **内置本地演示模式**
  - 尚未配置评测 API 凭证时，仍可完整体验试音、麦克风录音回放与 Part A/B/C 全部模拟考试流程。
- **标准化题库包 `.celst.zip`**
  - 单文件 zip 包含 `manifest.json` 与音频资源，三端内存中直接解压导入，方便自主编写与分享模拟卷。

---

## 技术栈

- **客户端框架**：Flutter (Dart 3) + Riverpod
- **音频采集与播放**：`record`（16kHz / 16-bit / 单声道 PCM）+ `just_audio` + `audio_session`
- **评测与判分**：讯飞语音评测（`/v2/open-ise`）、语音听写（`/v2/iat`）、星火大模型（`/v1.1/chat`，`domain: lite`）统一 WebSocket 协议
- **结果解析与题库**：`xml`、`archive`、`file_picker`、`shared_preferences`
- **自动化构建与部署**：GitHub Actions + Cloudflare Pages（可选配合 Zero Trust Access 访问控制）

---

## 快速开始

### 1. 配置 GitHub Secrets（可选，启用真实 AI 评分时填写）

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
3. 将 `keys.json` 转为单行 Base64 字符串：
   - **Linux / macOS**：`base64 -w 0 keys.json`（macOS：`base64 -i keys.json | tr -d '\n'`）
   - **Windows PowerShell**：`[Convert]::ToBase64String([IO.File]::ReadAllBytes("keys.json"))`
4. 打开仓库 **Settings → Secrets and variables → Actions → New repository secret**，新建 `XF_KEY_POOL_B64` 并粘贴上述 Base64 内容。

### 2. 云端构建与部署

推送代码至 `main` 分支后，GitHub Actions 会依次执行语法检查（`flutter analyze`）并自动构建：
- **Web**：输出 `build/web`（可自动部署至 Cloudflare Pages 并绑定自定义 HTTPS 域名）。
- **Android APK**：在 Actions Artifacts 中下载 `OpenCELST-Android-APK`。
- **Windows EXE**：在 Actions Artifacts 中下载 `OpenCELST-Windows-x64`。

---

## 路线图

- [ ] **Web 版先行上线**：复刻 5 屏 CELST 机考界面 + 试音与演示模式 + 绑定自定义域名
- [ ] **接入真实评测引擎**：打通 ISE 朗读四维评分、IAT 分段听写与 Spark Lite 开放题判分
- [ ] **多账号密钥池联调**：验证 `11200` / `11201` / 并发限流下的无感切换重推
- [ ] **三端自动化发版**：输出稳定可用的 Windows EXE 与 Android APK
- [ ] **后续扩展（按需挂载）**：轻量账号系统与跨端成绩/错词同步（控制流与音频流分离）

---

## 合规与免责声明

- 本项目为独立开发的非营利性开源英语听说学习与模拟训练工具，与任何商业软件或官方考试机构无隶属关系。
- 公开仓库**不包含**任何第三方 API 密钥、受版权保护的商业软件提取内容或未授权真题音视频；使用者请自行准备合法授权的模拟练习素材及官方 API 凭证。
- 模拟评分结果仅供日常学习与练习参考，不代表正式考试成绩。
- 请勿在公开仓库或公开分享的构建产物中暴露个人实名 API 凭证。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源，允许在保留版权与许可声明的前提下自由使用、修改与分发。
