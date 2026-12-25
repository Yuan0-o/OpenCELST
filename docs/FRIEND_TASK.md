# OpenCELST 协作任务书（朋友专属 · Track B：AI 自动出卷与配音题库流水线）

> **目的**：与主分支的 Flutter 客户端开发（Track A）**100% 物理隔离、零代码冲突**。你完成本任务并推送 PR 后，主程序会自动识别 `papers/index.json` 并把你生成的模拟卷直接放进网页版 / EXE / APK 的“选择在线题库”下拉框里！

---

## 1. 严格文件边界（防打架铁律）

### 你**独占**负责（只能新建/修改这些路径）
- `tools/`（AI 出卷脚本、TTS 配音打包脚本、校验脚本）
- `papers/`（生成的 `.celst.zip` 模拟卷及 `papers/index.json` 在线卷库索引）
- `.github/workflows/generate_paper.yml`（GitHub Actions 手动一键出新卷工作流）

### **严禁修改**（主程序 Track A 负责）
- `lib/**`、`test/**`、`pubspec.yaml`、`analysis_options.yaml`、`.gitignore`
- `.github/workflows/build_release.yml`
- `docs/ui-preview/**`

> **分支要求**：请**不要直接往 `main` 推送**！按下面流程走独立分支 + PR，零风险：
> ```bash
> git clone https://github.com/Yuan0-o/OpenCELST.git
> cd OpenCELST
> git checkout -b feat/ai-paper-generator
> # ...开发完成后...
> git add tools papers .github/workflows/generate_paper.yml
> git commit -m "feat(papers): add AI paper generator and initial CELST packs"
> git push -u origin feat/ai-paper-generator
> # 到 GitHub 仓库页点 "Compare & pull request" 创建 PR 到 main
> ```

---

## 2. 唯一对接契约（必须 100% 对齐字段名）

前端已经按以下结构写死了解析器，你生成的每个 `.celst.zip` 根目录必须包含 **`manifest.json`** 与 **`audio/*.mp3`**：

### 2.1 `manifest.json` 完整 Schema

```json
{
  "schemaVersion": 1,
  "id": "celst-ai-001",
  "title": "广东高考英语听说模拟卷（AI卷 001：校园环保）",
  "description": "由 OpenCELST AI 出卷流水线生成（含双人对话与英美双音色配音）",
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "audio/partA.mp3",
    "text": "120~140 词的高考难度英文朗读短文（禁止出现括号或方括号注释）",
    "highlightSentence": "从 text 中原样截取的一句代表性长句",
    "speakerHint": "British English · 约 135 词/分钟",
    "prepareSec": 60,
    "recordSec": 55
  },
  "partB": {
    "title": "Part B Role Play（角色扮演）",
    "fullScore": 16,
    "scenarioZh": "角色：你是学生李华。任务：（1）向……询问……；（2）回答电脑的 5 个提问。",
    "vocabHints": ["recycle（回收利用）", "volunteer（志愿者）"],
    "dialogueAudio": "audio/partB_dialogue.mp3",
    "dialogueTranscript": "双人对话英文全文（供核对）",
    "threeQuestions": [
      {
        "promptZh": "中文提问提示 1（例如：你们活动是什么时候举办的？）",
        "prepareSec": 20,
        "recordSec": 10,
        "keyPoints": ["when", "event", "hold"],
        "references": ["When was the event held?"],
        "computerReplyAudio": "audio/partB_reply1.mp3",
        "computerReplyTranscript": "电脑回答的英文原句"
      }
    ],
    "fiveAnswers": [
      {
        "questionAudio": "audio/partB_q1.mp3",
        "questionEn": "When was the event held?",
        "prepareSec": 10,
        "recordSec": 10,
        "keyPoints": ["last Saturday"],
        "references": ["Last Saturday.", "It was held last Saturday."]
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：2~3 句中文交代主角、起因、转折与结局。",
    "keywords": [
      { "en": "volunteer", "zh": "志愿者" },
      { "en": "rainstorm", "zh": "暴雨" },
      { "en": "help each other", "zh": "互相帮助" },
      { "en": "teamwork", "zh": "团队合作" },
      { "en": "proud", "zh": "自豪的" }
    ],
    "storyAudio": "audio/partC_story.mp3",
    "storyTranscript": "240~290 词的英文记叙文独白",
    "playCount": 2,
    "prepareSec": 60,
    "recordSec": 110,
    "keyPoints": [
      "8~10 条简洁英文核心踩分点，覆盖起因、发展、高潮、结果"
    ],
    "sampleAnswer": "110~150 词的标准第三人称转述范文"
  }
}
```

> **数量硬要求**：
> - `partB.threeQuestions` 必须正好 **3 题**（对应 `audio/partB_reply1.mp3` ~ `reply3.mp3`）。
> - `partB.fiveAnswers` 必须正好 **5 题**（对应 `audio/partB_q1.mp3` ~ `q5.mp3`）。
> - `partC.keywords` 建议 **5 个**（中英对照对象 `{"en": "...", "zh": "..."}`）。
> - 所有 `text` / `storyTranscript` **禁止**出现 `(` `)` `[` `]` 等舞台指示符。

### 2.2 `papers/index.json` 清单格式

前端网页版启动时会自动请求同源 `papers/index.json`：

```json
[
  {
    "id": "celst-ai-001",
    "title": "广东高考英语听说模拟卷（AI卷 001：校园环保）",
    "url": "papers/celst-ai-001.celst.zip",
    "topic": "校园环保",
    "createdAt": "2026-12-26"
  }
]
```

> 注意：`url` 使用**相对路径** `papers/<id>.celst.zip`（不要写死 `https://opencelst.cv/...`），这样无论在 GitHub Pages 还是以后切到 `opencelst.cv` 都能零改动直接加载！

---

## 3. 具体开发任务（共 4 个小件，Python 3.11+）

### 任务 1：`tools/ai_paper_generator.py`
- 通过环境变量读取大模型凭证（**绝不硬编码 API Key**）：
  - `LLM_BASE_URL`（例如 `https://api.deepseek.com/v1` 或智谱免费 `https://open.bigmodel.cn/api/paas/v4`）
  - `LLM_API_KEY`
  - `LLM_MODEL`（默认如 `deepseek-chat` 或 `glm-4-flash`）
- 命令行参数：`python tools/ai_paper_generator.py --topic "校园环保" --id celst-ai-001 --out work/celst-ai-001`
- 生成符合上面 2.1 Schema 的 `manifest.json` 和一份供 TTS 拼接双人对话用的 `dialogue_lines.json`（每句标记 `speaker: "M" | "F"` + `text`）。

### 任务 2：`tools/tts_packager.py`
- 依赖：`pip install edge-tts` + 系统 `ffmpeg`（均完全免费，无需购买语音 API）。
- 推荐高考仿真音色（`rate="-10%"` 贴合高考语速）：
  - 女声（旁白 / Li Hua）：`en-GB-SoniaNeural` 或 `en-US-JennyNeural`
  - 男声（Tom / 提问者）：`en-GB-RyanNeural` 或 `en-US-GuyNeural`
- 合成清单：
  - `audio/partA.mp3`（朗读全文）
  - `audio/partB_dialogue.mp3`（按 `dialogue_lines.json` 男女交替合成，句间用 `ffmpeg` 插入 0.5 秒静音合并）
  - `audio/partB_reply1.mp3` ~ `reply3.mp3`
  - `audio/partB_q1.mp3` ~ `q5.mp3`
  - `audio/partC_story.mp3`
- 打包输出 `papers/<id>.celst.zip`，并自动追加/更新 `papers/index.json`。
- 完成后清理中间临时文件（不要把零散 mp3 传进仓库）。

### 任务 3：`tools/validate_pack.py`
- 命令行：`python tools/validate_pack.py papers/celst-ai-001.celst.zip`
- 检查项：
  - zip 可正常解压且包含 `manifest.json`
  - `threeQuestions` 长度 == 3、`fiveAnswers` 长度 == 5
  - `manifest.json` 里引用的每一个 `audio/*.mp3` 在 zip 中都真实存在且文件大小 > 1KB
  - `partA.text` 不包含括号 `(` `)` `[` `]`
- 全部通过返回退出码 `0`，否则打印明确错误并返回非 `0`。

### 任务 4：`.github/workflows/generate_paper.yml`
- 触发方式：`workflow_dispatch`（手动输入 `topic` 和 `paper_id` 即可在 GitHub 网页一键出新卷！）
- 步骤：装 Python + `ffmpeg` + `edge-tts` → 调 `ai_paper_generator.py`（读取仓库 Secrets `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`）→ 调 `tts_packager.py` → 调 `validate_pack.py` → 自动把新 `.celst.zip` 与更新后的 `papers/index.json` 提交。

---

## 4. 首批交付验收标准（DoD）

- [ ] 提交了 `tools/ai_paper_generator.py`、`tools/tts_packager.py`、`tools/validate_pack.py`、`tools/requirements.txt` 与 `.github/workflows/generate_paper.yml`。
- [ ] 在 `papers/` 下放好了 **2~3 套** 已合成真实配音的 `.celst.zip` 模拟卷（建议主题：`校园环保`、`科技与学习`、`传统文化体验`）及对应的 `papers/index.json`。
- [ ] 所有 `.celst.zip` 均通过 `python tools/validate_pack.py` 检查，且单卷体积控制在 **4 MB 以内**（推荐 MP3 码率 48~64 kbps 单声道，网页加载飞快！）。
- [ ] 没有修改 `lib/`、`test/`、`pubspec.yaml`、`.github/workflows/build_release.yml` 中的任何文件。
- [ ] 通过独立分支 `feat/ai-paper-generator` 提交 PR 到 `main`。
