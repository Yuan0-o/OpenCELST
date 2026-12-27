# OpenCELST 试卷包格式规范（Schema v3）

本文档定义 OpenCELST `.zip` 试卷包的标准格式（**Schema v3**），与 [`CELST流程规格.md`](../../CELST流程规格.md) 中核实的广东高考英语听说考试（CELST）完整流程一一对应。

- 扩展名：统一使用纯 **`.zip`**（严禁使用历史双扩展名）。
- 编码：所有 JSON 与字幕文本必须为 **UTF-8**。
- 兼容性：客户端与 `tools/validate_pack.py` 同时完整兼容 **Schema v1 / v2**（旧版 `audio/`、`video/` 目录布局）与 **Schema v3**（新版 `media/` 目录布局）。

## 1. 推荐目录结构（Schema v3）

```text
my-paper.zip
├── manifest.json                 # 【必填】试卷元数据、题目文本、流程参数与媒体索引
└── media/
    ├── partA/
    │   ├── video.mp4             # 【可选/推荐】Part A 原真题视频（H.264/AAC MP4）
    │   ├── audio.mp3             # 【条件必填】Part A 示范朗读音频（若已内嵌 video.mp4 可省略）
    │   └── subtitles.srt         # 【可选】Part A 外挂 SRT/VTT 字幕（manifest 未填 subtitles 时自动解析）
    ├── partB/
    │   ├── dialogue.mp3          # 【必填】Part B 双人对话音频（单遍，考试中播放 1 遍）
    │   ├── reply1.mp3            # 【必填】三问第 1 题电脑回答音频（单遍，考试中播放 2 遍，间隔 2.7s）
    │   ├── reply2.mp3            # 【必填】三问第 2 题电脑回答音频
    │   ├── reply3.mp3            # 【必填】三问第 3 题电脑回答音频
    │   ├── question1.mp3         # 【必填】五答第 1 题英文提问音频（仅题目本体，不含引导语）
    │   ├── question2.mp3         # 【必填】五答第 2 题英文提问音频
    │   ├── question3.mp3         # 【必填】五答第 3 题英文提问音频
    │   ├── question4.mp3         # 【必填】五答第 4 题英文提问音频
    │   └── question5.mp3         # 【必填】五答第 5 题英文提问音频
    ├── partC/
    │   └── story.mp3             # 【必填】Part C 故事独白音频（单遍，考试中播放 2 遍，间隔 5s）
    └── prompts/                  # 【可选】自定义系统引导语音频（通过 manifest.prompts 映射覆盖内置音频）
        └── *.mp3
```

> 音频建议编码：MP3 单声道、64kbps、24kHz（响度标准化 `-11 LUFS`）。若 ZIP 内存在 `media/partA/video.mp4`、`media/partA/subtitles.srt` 或 `media/partA/subtitles.vtt`（也兼容旧版 `video/partA.mp4`、`video/partA.srt`、`subtitles/partA.srt`），即使未在 `manifest.json` 中显式填写路径，客户端也会自动绑定与解析。

## 2. `manifest.json` 完整示例（Schema v3）

```json
{
  "schemaVersion": 3,
  "id": "celst-sample-v3",
  "title": "自定义模拟卷 · 校园环保",
  "description": "按 Schema v3 封装的广东高考英语听说模拟卷",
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
  "prompts": {
    "partA_prep": "media/prompts/partA_prep.mp3"
  },
  "partA": {
    "title": "Part A Reading Aloud（模仿朗读）",
    "fullScore": 20,
    "modelAudio": "media/partA/audio.mp3",
    "videoAsset": "media/partA/video.mp4",
    "burnedInSubtitles": false,
    "subtitles": [
      { "startMs": 0, "endMs": 4200, "text": "First sentence shown on screen." }
    ],
    "text": "95 to 115 words English passage without any parentheses or brackets.",
    "highlightSentence": "First sentence shown on screen.",
    "prepareSec": 60,
    "recordSec": 58,
    "durationSec": 58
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
        "replyGapMs": 2700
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
        "questionPlayCount": 1,
        "includesLeadIn": false
      }
    ]
  },
  "partC": {
    "title": "Part C Retelling（故事复述）",
    "fullScore": 24,
    "storyHintZh": "梗概：1 句精炼中文（25~45 字）交代主角、起因、转折与结局。",
    "keywords": [
      { "en": "recycle", "zh": "回收" },
      { "en": "poster", "zh": "海报" },
      { "en": "encourage", "zh": "鼓励" },
      { "en": "teamwork", "zh": "团队合作" },
      { "en": "proud", "zh": "自豪的" }
    ],
    "storyAudio": "media/partC/story.mp3",
    "storyTranscript": "185 to 210 words English monologue without parentheses or brackets.",
    "playCount": 2,
    "synopsisReadSec": 15,
    "interPlayGapSec": 5,
    "prepareSec": 60,
    "retellCountdownSec": 5,
    "recordSec": 120,
    "keyPoints": ["Core scoring point 1"],
    "sampleAnswer": "Third-person retelling sample answer."
  }
}
```

## 3. `flow` 默认参数表（对齐真实机考）

| 字段 | 默认值 | 说明 |
| --- | ---: | --- |
| `partAPrepSec` | `60` | Part A 练读准备时间（秒） |
| `partAListenAgainCountdownSec` | `5` | Part A 再听前小数字倒计时（秒） |
| `partARecordCountdownSec` | `5` | Part A 录音前小数字倒计时（秒） |
| `partBScenarioReadSec` | `30` | Part B 情景阅读时间（秒） |
| `partBCountdownSec` | `3` | Part B 情景页叠加红色大数字倒计时（秒） |
| `partBAskPrepSec` | `20` | Part B 三问每题准备时间（秒） |
| `partBAskRecordSec` | `10` | Part B 三问每题录音时间（秒） |
| `partBReplyPlayCount` | `2` | Part B 三问电脑回答播放遍数（1 或 2） |
| `partBReplyGapMs` | `2700` | Part B 三问电脑回答两遍间隔（毫秒） |
| `partBAnsLeadPauseMs` | `2700` | Part B 五答引导语后至问题开始停顿（毫秒） |
| `partBAnsPlayCount` | `1` | Part B 五答电脑问题播放遍数（1 或 2） |
| `partBAnsPrepSec` | `10` | Part B 五答每题准备时间（秒） |
| `partBAnsRecordSec` | `10` | Part B 五答每题录音时间（秒） |
| `partCSynopsisReadSec` | `15` | Part C 看梗概与关键词时间（秒） |
| `partCInterPlayGapSec` | `5` | Part C 两遍故事间隔倒计时（秒） |
| `partCPrepSec` | `60` | Part C 组织复述准备时间（秒） |
| `partCRetellCountdownSec` | `5` | Part C 复述录音前小数字倒计时（秒） |
| `partCRecordSec` | `120` | Part C 复述录音时间（秒） |

## 4. `prompts` 可覆盖系统引导语键名

`manifest.prompts` 为可选对象，键名为内置引导语标识，值为 ZIP 内相对路径（须真实存在且 > 1KB）：

- `exam_intro`：开场说明（Welcome...）
- `partA_intro`：Part A 题型说明
- `partA_prep`：Part A 准备指令（"Now you have ONE minute to practise reading."）
- `partA_listen_again`：Part A 再听指令（"Now listen to the speaker once again..."）
- `partA_record`：Part A 录音指令（"Now read as the speaker in the video."）
- `partB_intro`：Part B 题型说明（含结尾 "Now please listen to the speaker."）
- `partB_ask_prompt`：三问说明
- `partB_ans_prompt`：五答说明
- `partB_q1_lead` .. `partB_q5_lead`：五答第 1～5 题引导语（"Please get ready to answer the first/second/third/fourth/fifth question."）
- `partC_intro`：Part C 题型说明（含 "based on what you have heard."）
- `partC_retell`：Part C 复述指令（"Now please get ready. When you hear a beep, begin to retell it."）

## 5. 强校验规则与 v1/v2 兼容

- `manifest.json` 必须位于 ZIP 根目录且根节点为 JSON 对象。
- `schemaVersion` 须为 `1`、`2` 或 `3`（缺省按 `1` 处理）。
- `partB.threeQuestions` 必须正好 **3 题**，`partB.fiveAnswers` 必须正好 **5 题**。
- `partA.text` 与 `partC.storyTranscript` 禁止包含 `()` `[]`。
- 所有音频文件必须真实存在且 > 1KB；`videoAsset` 若指定则必须真实存在且 > 10KB。
- `schemaVersion: 3` 且已内嵌 `videoAsset` 时，允许省略 `partA.modelAudio`。
- `flow`、`videoTimeline`、`subtitles` 内数值必须为有限非负数（拒绝 `NaN` / `Infinity`）。
- 校验命令：`python3 tools/validate_pack.py my-paper.zip`。

## 6. 与内置 48 套真题（远端合轨音频）的差异说明

内置 48 套真题 JSON 指向远端合轨 `partB.m4a`（已包含电脑回答两遍播报与五答引导语）：

- 客户端自动区分：**`.zip` 单段音频**默认三问电脑回答播 **2 遍（间隔 2.7s）**、五答先播内置引导语再停 **2.7s** 后播问题 **1 遍**；
- **内置真题远端合轨片段**（`replyEndSec - replyStartSec >= 20s` 或存在 `questionStartSec/questionEndSec`）自动按 `1` 遍 / `includesLeadIn: true` 播放，避免重复播报。
