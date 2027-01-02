# OpenCELST：从真实 ~60s 视频到 Part C 完整 `.zip` 题包制作全流程

本文档记录一套标准广东高考英语听说模拟卷（Part A + Part B + Part C）从拉取真实横屏高清视频素材开始，到最终封装并通过校验的 `.zip` 题包的完整操作流程。

## 1. 准备与目录结构

创建工作目录 `work/<paper_id>/`：

```text
work/<paper_id>/
├── manifest.json
├── dialogue_lines.json
└── media/
    ├── partA/
    │   ├── video.mp4          # 可选（若嵌入本地视频）或写入 videoSource 直链
    │   ├── audio.mp3          # 58~62s 美式旁白（无系统提示音）
    │   └── subtitles.srt      # 毫秒对齐字幕
    ├── partB/
    │   ├── dialogue.mp3       # 1 遍情景对话（85~115 词）
    │   ├── reply1.mp3..3.mp3  # 三问电脑回答（单遍，45~70 词）
    │   └── question1.mp3..5.mp3 # 五答纯英文问句本体（不含引导语，单遍）
    └── partC/
        └── story.mp3          # Part C 故事独白（185~210 词，单遍）
```

> **提示音去重铁律**：所有 Part A/B/C 媒体文件**严禁**混入原视频或原录音自带的系统提示语（如 `"Now listen to the speaker."`、`"Please get ready to answer the first question."` 等），统一由客户端内置提示音播放。

## 2. Step 1 — 拉取真实 ~60s 横屏视频（Part A 素材）

优先从无版权或授权清晰的横屏视频源获取 45~70 秒、分辨率 ≥ 1280×720（16:9）的自然/人文/科普/日常素材：

1. **推荐来源**：Pexels、Pixabay、Coverr、Vimeo（CC 许可）、Europeana、Wikimedia Commons。
2. **下载转码自托管（唯一允许播放路径）**：生卷时将选中 clip 下载到临时目录，裁剪/拼接至与 `media/partA/audio.mp3` 等长，转码为静音 720p H.264 MP4（`-an -movflags +faststart`），经 `ffprobe` 校验通过后上传至自有 R2 `videos/part_a/<paper_id>.mp4`，并通过自有 `download.opencelst.cv` 域名播放；禁止外链播放与运行时回源代理。

```bash
# 示例：下载并裁剪为 59s 720p MP4（移除原声轨道）
ffmpeg -y -i raw_clip.mp4 -t 59 -an -vf "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720" \
  -c:v libx264 -preset veryfast -crf 24 -movflags +faststart \
  work/<paper_id>/media/partA/video.mp4
```

## 3. Step 2 — 命制全卷剧本与题目 JSON

按广东高考 3500 词范围编写 `manifest.json`（完整字段见 `docs/PAPER_PACK_SPEC.md`）：

- **Part A（20 分）**：95~110 词、7~9 句纪录片旁白；不含括号或方括号；`flow.partAPrepSec = 60`。
- **Part B（16 分）**：
  - `scenarioZh`：简洁中文角色任务说明（Mary 提问，Tom 回答）。
  - `dialogueLines`：85~115 词、6~8 轮自然对话，与 `dialogueTranscript` 一致。
  - `threeQuestions`（3 题，共 6 分）：每题 `prepareSec=20`、`recordSec=10`、`replyPlayCount=2`、`replyGapMs=2000`；`computerReplyTranscript` 仅写单遍文本（45~70 词）。
  - `fiveAnswers`（5 题，共 10 分）：每题 `prepareSec=10`、`recordSec=10`、`questionPlayCount=2`、`questionGapMs=2000`、`includesLeadIn=false`；`questionEn` 仅写纯英文问句本体，严禁包含引导语。
- **Part C（24 分）**：
  - `storyHintZh`：1 句精炼中文梗概（25~45 字）。
  - `keywords`：正好 5 组按时间顺序排列的 `{en, zh}`。
  - `storyTranscript`：185~210 词第三人称过去时记叙文（起因 → 转折 → 行动 → 结局）。
  - `keyPoints`：8~10 条按时间顺序排列的英文核心踩分点。
  - `sampleAnswer`：130~165 词参考复述范文。
- **`flow` 统一时间参数**：
  ```json
  {
    "partBReplyPlayCount": 2,
    "partBReplyGapMs": 2000,
    "partBAnsLeadPauseMs": 900,
    "partBAnsPlayCount": 2,
    "partBAnsGapMs": 2000
  }
  ```

## 4. Step 3 — 合成带自然停顿与语调起伏的音频与字幕

使用仓库自带脚本合成 MP3（单声道、24kHz、64kbps、响度标准化 `-11 LUFS`）：

- Part A 旁白：`en-US-AndrewNeural`（备选 `en-US-AriaNeural`），按句切分并带微幅语调/语速变化与句间停顿。
- Part B 对话与问答、Part C 独白：`en-GB-SoniaNeural`（女声）+ `en-GB-RyanNeural`（男声），疑问句自动略微升调、长句略放缓、句间插入自然静音停顿。

```bash
python3 tools/tts_packager.py --in work/<paper_id> --topic "示例主题"
```

如需将 Part A 旁白与毫秒对齐字幕（`.srt`）直接合成为单轨视频：

```bash
ffmpeg -y -i work/<paper_id>/media/partA/video.mp4 -i work/<paper_id>/media/partA/audio.mp3 \
  -c:v copy -c:a aac -b:a 96k -shortest -movflags +faststart \
  work/<paper_id>/media/partA/video_with_audio.mp4
```

## 5. Step 4 — 封装与校验 `.zip` 题包

打包时确保 `manifest.json` 位于 ZIP 根目录，并用 `tools/validate_pack.py` 严格校验结构、音频完整性、时长与字段规范：

```bash
python3 tools/validate_pack.py papers/<paper_id>.zip
```

## 6. Step 5 — 上传至在线题库与更新索引

1. 上传 `papers/<paper_id>.zip` 至 Cloudflare R2 `exercises/<date>/<paper_id>.zip`（禁止放入 `releases/`）。
2. 如需对历史或批量题包做规范化重排（2000ms/900ms/2000ms、剥离五答引导语）：
   ```bash
   python3 tools/rearrange_r2_papers.py --prefix exercises/ --apply
   ```
3. 刷新 `exercise_catalog.json` / `index.json` 并清理对应 CDN 缓存。
