# OpenCELST 试卷包格式规范

本文档定义 OpenCELST `.zip` 试卷包的标准格式，与广东高考英语听说考试（CELST）完整流程一一对应。

- 扩展名：统一使用 **`.zip`**。
- 编码：所有 JSON 与字幕文本必须为 **UTF-8**。
- 标准布局：根目录放置 `manifest.json`，全部媒体文件统一放置于 `media/` 目录。
- 板块范围：通过顶层可选字段 `section` 指定 `full`（默认全卷）、`part_a`、`part_b` 或 `part_c` 专项包。

## 1. 标准目录结构

```text
my-paper.zip
├── manifest.json                 # 【必填】试卷元数据、section、题目文本、流程参数与媒体索引
└── media/
    ├── partA/                    # section 为 full 或 part_a 时使用
    │   ├── video.mp4             # 【可选/离线】Part A 视频（H.264/AAC MP4，> 10KB；AI 生成卷不内嵌视频）
    │   ├── audio.mp3             # 【条件必填】Part A 示范朗读音频（若已内嵌 video.mp4 可省略）
    │   └── subtitles.srt         # 【可选】Part A 外挂 SRT/VTT 字幕（manifest 未填 subtitles 时自动解析）
    ├── partB/                    # section 为 full 或 part_b 时使用
    │   ├── dialogue.mp3          # 【必填】Part B 双人对话音频（单遍，考试中播放 1 遍）
    │   ├── reply1.mp3            # 【必填】三问第 1 题电脑回答音频（单遍，考试中播放 2 遍，间隔 5s）
    │   ├── reply2.mp3            # 【必填】三问第 2 题电脑回答音频
    │   ├── reply3.mp3            # 【必填】三问第 3 题电脑回答音频
    │   ├── question1.mp3         # 【必填】五答第 1 题英文提问音频（单遍，仅题目本体，不含引导语，考试中播放 2 遍，间隔 5s）
    │   ├── question2.mp3         # 【必填】五答第 2 题英文提问音频
    │   ├── question3.mp3         # 【必填】五答第 3 题英文提问音频
    │   ├── question4.mp3         # 【必填】五答第 4 题英文提问音频
    │   └── question5.mp3         # 【必填】五答第 5 题英文提问音频
    ├── partC/                    # section 为 full 或 part_c 时使用
    │   └── story.mp3             # 【必填】Part C 故事独白音频（单遍，考试中播放 2 遍，间隔 5s）
    └── prompts/                  # 【可选】自定义系统引导语音频（通过 manifest.prompts 映射覆盖内置音频）
        └── *.mp3
```

> 音频建议编码：MP3 单声道、64kbps、24kHz（响度标准化 `-11 LUFS`）。导入时自动忽略 `__MACOSX/`。AI 生成的 `.zip` 试卷包**不内嵌视频文件**，仅打包 `media/partA/audio.mp3` 并通过 `partA.videoSource` 写入高清视频直链；若 ZIP 内存在 `media/partA/video.mp4`、`media/partA/subtitles.srt` 或 `media/partA/subtitles.vtt`，即使未在 `manifest.json` 中显式填写路径，客户端也会自动绑定与解析。

## 2. `manifest.json` 完整示例

```json
{
  "id": "celst-sample-01",
  "section": "full",
  "title": "自定义模拟卷 · 校园环保",
  "description": "按 OpenCELST 统一标准封装的广东高考英语听说模拟卷",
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
      "durationMs": 58000,
      "clips": [
        {
          "url": "https://videos.pexels.com/video-files/123456/123456-hd_1920_1080_30fps.mp4",
          "fallbackUrl": "https://videos.pexels.com/video-files/123456/123456-sd_960_540_30fps.mp4",
          "posterUrl": "https://images.pexels.com/videos/123456/pexels-photo-123456.jpeg",
          "kind": "video",
          "startMs": 0,
          "endMs": 58000,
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
      { "startMs": 0, "endMs": 4200, "text": "First sentence shown on screen." }
    ],
    "text": "95 to 115 words English passage without any parentheses or brackets.",
    "highlightSentence": "First sentence shown on screen.",
    "speakerHint": "en-US-AndrewNeural",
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
| `partBReplyGapMs` | `5000` | Part B 三问电脑回答两遍间隔（毫秒） |
| `partBAnsLeadPauseMs` | `2700` | Part B 五答引导语后至问题开始停顿（毫秒） |
| `partBAnsPlayCount` | `2` | Part B 五答电脑问题播放遍数（1 或 2） |
| `partBAnsGapMs` | `5000` | Part B 五答电脑问题两遍间隔（毫秒） |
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

## 5. 强校验规则

- `manifest.json` 必须位于 ZIP 根目录且根节点为 JSON 对象。
- `section` 可选（默认 `full`），仅支持 `full`、`part_a`、`part_b`、`part_c`；专项包仅校验并要求对应板块的字段与音频。
- `partB.threeQuestions` 必须正好 **3 题**，`partB.fiveAnswers` 必须正好 **5 题**；`dialoguePlayCount`、`replyPlayCount`、`questionPlayCount` 若指定须为整数 `1` 或 `2`（标准值：`dialoguePlayCount: 1`、`replyPlayCount: 2`、`questionPlayCount: 2`）。
- `threeQuestions[*].replyGapMs` 与 `fiveAnswers[*].questionGapMs` 若指定须为有限非负数值（标准值：`5000` 毫秒）；`fiveAnswers[*].includesLeadIn` 若指定须为布尔值（标准值：`false`）。
- `partA.text` 与 `partC.storyTranscript` 禁止包含 `()` `[]`。
- 所有音频文件必须真实存在且 > 1KB；`videoAsset` 若指定则必须真实存在且 > 10KB。
- `partA.modelAudio` 与 `partA.videoAsset` 不能同时为空；已内嵌 `videoAsset` 时，允许省略 `partA.modelAudio`；**使用外链 `videoSource` 而未内嵌 `videoAsset` 时，`partA.modelAudio` 仍不可为空且文件须 > 1KB**。
- `partA.videoTimeline` 若指定，须含有限非负 `listenStartSec`、`listenEndSec`、`recStartSec`、`recEndSec`，且 `listenEndSec > listenStartSec`、`recEndSec > recStartSec`。
- `partA.videoSource` 若指定，须含非空 `provider`（支持 `pexels` / `pixabay` / `coverr` / `vimeo` / `europeana` / `wikimedia` / `stock_playlist` / `direct_url` / `bilibili` / `youtube`）与 `mode`（`clip_playlist` / `single_stream` / `youtube_embed` / `vimeo_embed`）；`clips` 若存在须为数组且每条 `url` 以 `http://` 或 `https://` 开头。
- `flow`、`videoTimeline`、`subtitles` 内数值必须为有限非负数（拒绝 `NaN` / `Infinity` / 布尔值）。
- 校验命令：`python3 tools/validate_pack.py my-paper.zip`（与 `rust/crates/opencelst-core/src/pack.rs` 及客户端导入器契约一致）。

## 6. Part A 视频抓取与分发来源

完整流式架构与缓存矩阵详见 [`VIDEO_STREAMING_ARCHITECTURE.md`](VIDEO_STREAMING_ARCHITECTURE.md)：

- **AI 生成模拟卷（零 VPS 存储）**：`server/part_a_video.py` 与 `server/app.py` 从内置 20 组纪录片主题（`DOCUMENTARY_SEED_THEMES`）随机抽取 2 组作为检索种子，执行四层自动降级（Vimeo / Europeana / Coverr 同时保留并均衡轮询，优先完整视频）：
  - **Tier 1**：默认按 `PARTA_VIDEO_PROVIDER_ORDER`（`vimeo,europeana,pexels,pixabay,coverr`）过滤已配置源；当配置了 `Vimeo` 或 `Europeana`（且未显式覆盖顺序）时，将已配置的 **`Vimeo` / `Europeana` / `Coverr`** 一并纳入主力轮询池（`PARTA_VIDEO_PROVIDER_ROTATION=1` 默认开启，均衡使用、故障自动切换）；优先单段 `>= 60s`（上限 `600s`）已核实时长完整视频，其次估算完整与 `>= 45s`（`PARTA_MIN_CLIP_SEC`）近完整单段，若当前轮询源多段动态高清视频已覆盖目标时长亦直接选用。`Vimeo`（支持 Token 与 `VIMEO_CLIENT_ID`/`VIMEO_CLIENT_SECRET` OAuth 交换；遇 `filter=CC` 返回 `400` 或空结果时自动回退至 `filter=CC` 无 `filter_playable` 及 `filter=embeddable`；仅 `public` 只读权限无直链时输出合规 `kind: "vimeo_embed"` 播放器地址与封面图）、`Europeana`（`X-Api-Key`、`profile=rich`、多格式时长解析）、`Coverr`（过滤缩略图 URL 并优先排除 `still shot` 静帧描述）、`Pexels` / `Pixabay` 均支持带冷却轮换（限流 / `401` / `403` 按 `Retry-After`、`X-RateLimit-Reset` 或默认 `300s` 冷却）。
  - **Tier 1b / 2**：主力池均无可用视频时降级至备选完整源（Pexels / Pixabay）与 Pexels Popular（`/v1/videos/popular`），总覆盖不足 `60s` 时补齐候选池。
  - **Tier 3（免 Key 兜底）**：**Wikimedia Commons**（`generator=search` + `filemime:video/webm` + `prop=videoinfo`，要求拉丁标题、横屏高清 WebM/MP4、原文件 `<= 80MB`，排除 Ogg/Theora/QuickTime，宽松时长下限 `20s`）。
  - **Tier 4（离线回退）**：`gradient_fallback` 纯动态渐变画布 + `media/partA/audio.mp3` + 毫秒级同步字幕（绝不使用静态图片拼接视频）。
  - **看画面写稿与打包**：将抓取片段的 `title` / `description` / `tags` / `duration_sec` 注入 Prompt 编写 95～115 词 `partA.text`，合成 `media/partA/audio.mp3`（58～62s）并组装 `partA.videoSource`（`mode: "clip_playlist"`，`hasAudioTrack: false`），显式移除 `videoAsset` 与 `videoUrl`，不向 `.zip` 打包 `.mp4`。
- **无状态解析接口（`GET /api/video/resolve`）**：内存 LRU + TTL 缓存最多 500 条、零落盘、零视频字节代理——B站直链 15 分钟（`900s`，支持可选 `BILIBILI_SESSDATA`）、素材直链 30 分钟（`1800s`）、YouTube oEmbed 60 分钟（`3600s`）；旧端点 `GET /videos/{filename}` 固定返回 `HTTP 410 Gone`。
- **内置 48 套真题（2016–2026）**：媒体归档位于 GitHub prerelease 标签 `media-2016-2026`，由 VPS `/var/www/opencelst-media` 经 Nginx `location ^~ /media/` 静态直出（主 `api.opencelst.cv`，备 `app.opencelst.cv`，`provider: "direct_url"`、`mode: "single_stream"`）。
- **扩展与自制卷**：支持 B站直链解析（`provider: "bilibili"`）、YouTube 官方无 Cookie 嵌入（`provider: "youtube"`，`youtube-nocookie.com`）与离线内嵌 `media/partA/video.mp4`（`videoAsset`）。

## 7. 标准广东高考英语听说流程与 Part B 音频契约

### 7.1 标准考试顺序（Part B Role Play）

1. **情景阅读**：30 秒（`partBScenarioReadSec: 30`）
2. **倒计时**：3-2-1 红色大数字（`partBCountdownSec: 3`）
3. **双人对话**：播放 **1 遍**（`dialoguePlayCount: 1`）
4. **三问说明** → **三问 × 3**：每题准备 **20 秒** → "滴"声后录音提问 **10 秒** → 电脑回答 **第 1 遍** → 间隔 **5 秒**（`replyGapMs: 5000`）→ 电脑回答 **第 2 遍**（`replyPlayCount: 2`）
5. **五答说明** → **五答 × 5**：每题先播内置系统引导语（`Please get ready to answer the X question.`）→ 停顿 **2.7 秒**（`partBAnsLeadPauseMs: 2700`）→ 电脑提问 **第 1 遍** → 间隔 **5 秒**（`questionGapMs: 5000`）→ 电脑提问 **第 2 遍**（`questionPlayCount: 2`）→ 准备 **10 秒** → "滴"声后录音作答 **10 秒**

### 7.2 单遍音频源契约（禁止预拼重复/引导语）

- `media/partB/reply1.mp3` ～ `reply3.mp3`（以及 `computerReplyTranscript`）：**必须仅为单遍电脑回答**，严禁预先重复拼接两遍；两遍播放与 5s 间隔统一由客户端按 `replyPlayCount: 2` / `replyGapMs: 5000` 控制。
- `media/partB/question1.mp3` ～ `question5.mp3`（以及 `questionEn`）：**必须仅为单遍纯英文提问本体**，严禁预先重复拼接两遍，也严禁包含 `"Please get ready to answer the ... question."` 引导语；须显式写入 `includesLeadIn: false`、`questionPlayCount: 2`、`questionGapMs: 5000`。

### 7.3 与内置 48 套真题（远端 `partB.m4a`）的播放行为

- **`.zip` 题包与内置 48 套真题（已拆分单段时间戳）**行为一致：三问电脑回答播 **2 遍（间隔 5s，`replyPlayCount: 2, replyGapMs: 5000`）**；五答先播内置引导语（`includesLeadIn: false`）再停 **2.7s** 后播电脑提问 **2 遍（间隔 5s，`questionPlayCount: 2, questionGapMs: 5000`）**。
- **旧版未拆分远端合轨片段**（`replyEndSec - replyStartSec >= 42s`，或未指定 `questionPlayCount: 2` 且 `questionEndSec - questionStartSec >= 9s`）仍自动回退为 `1` 遍 / `includesLeadIn: true`，避免重复播报。
