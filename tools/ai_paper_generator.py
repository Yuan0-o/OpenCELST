#!/usr/bin/env python3
"""AI 出卷：调用 OpenAI 兼容的大模型接口，生成一套 CELST 模拟卷。

输出到 --out 目录：
  manifest.json       符合 docs/FRIEND_TASK.md 2.1 Schema 的卷子数据
  dialogue_lines.json Part B 双人对话逐句稿（speaker: "M" | "F"），供 tts_packager 拼接配音

凭证只从环境变量读取，绝不硬编码：
  LLM_BASE_URL  例如 https://api.deepseek.com/v1 或 https://open.bigmodel.cn/api/paas/v4
  LLM_API_KEY   你的 API Key
  LLM_MODEL     例如 deepseek-chat 或 glm-4-flash

用法：
  python tools/ai_paper_generator.py --topic "校园环保" --id celst-ai-001 --out work/celst-ai-001
"""
import argparse
import json
import os
import re
import sys
import urllib.request

SYSTEM_PROMPT = """你是一名广东省高考英语听说考试（CELST）命题专家。请按给定主题命制一套完整的模拟卷，只输出一个 JSON 对象，不要输出任何解释文字或 Markdown 代码块标记。

JSON 结构（字段名必须完全一致）：
{
  "manifest": {
    "schemaVersion": 1,
    "id": "<试卷ID>",
    "title": "AI 模拟卷 · <主题>",
    "description": "由 OpenCELST AI 出卷流水线生成（含双人对话与英音双音色配音）",
    "partA": {
      "title": "Part A Reading Aloud（模仿朗读）",
      "fullScore": 20,
      "modelAudio": "audio/partA.mp3",
      "text": "95~115 词的英文朗读短文，高考难度，禁止出现括号或方括号",
      "highlightSentence": "从 text 中原样截取的一句代表性长句",
      "speakerHint": "British English · 约 135 词/分钟",
      "prepareSec": 60,
      "recordSec": 55
    },
    "partB": {
      "title": "Part B Role Play（角色扮演）",
      "fullScore": 16,
      "scenarioZh": "角色：你是学生李华。任务：（1）向……询问……；（2）回答电脑的 5 个提问。",
      "vocabHints": ["word（中文）", "word（中文）"],
      "dialogueAudio": "audio/partB_dialogue.mp3",
      "dialogueTranscript": "双人对话英文全文，每句一行，句首标 M: 或 F:",
      "threeQuestions": [
        {
          "promptZh": "中文提问提示",
          "prepareSec": 20,
          "recordSec": 10,
          "keyPoints": ["关键词"],
          "references": ["参考英文问句"],
          "computerReplyAudio": "audio/partB_reply1.mp3",
          "computerReplyTranscript": "电脑回答的英文原句"
        }
      ],
      "fiveAnswers": [
        {
          "questionAudio": "audio/partB_q1.mp3",
          "questionEn": "英文提问",
          "prepareSec": 10,
          "recordSec": 10,
          "keyPoints": ["答案踩分点"],
          "references": ["参考答案"]
        }
      ]
    },
    "partC": {
      "title": "Part C Retelling（故事复述）",
      "fullScore": 24,
      "storyHintZh": "梗概：2~3 句中文交代主角、起因、转折与结局。",
      "keywords": [{"en": "word", "zh": "中文"}],
      "storyAudio": "audio/partC_story.mp3",
      "storyTranscript": "145~165 词的英文记叙文独白（约 1 分钟），禁止出现括号或方括号",
      "playCount": 2,
      "prepareSec": 60,
      "recordSec": 120,
      "keyPoints": ["8~10 条简洁英文核心踩分点"],
      "sampleAnswer": "110~150 词的第三人称转述范文"
    }
  },
  "dialogueLines": [{"speaker": "F", "text": "英文台词"}, {"speaker": "M", "text": "英文台词"}]
}

硬性要求：
- threeQuestions 正好 3 题，computerReplyAudio 依次为 audio/partB_reply1.mp3 ~ reply3.mp3
- fiveAnswers 正好 5 题，questionAudio 依次为 audio/partB_q1.mp3 ~ q5.mp3
- partC.keywords 正好 5 个中英对照
- partA.text 严格 95~115 词；partC.storyTranscript 145~165 词（约 1 分钟）；sampleAnswer 110~150 词
- partA.text 与 storyTranscript 禁止出现 ( ) [ ] 等舞台指示符
- Part B 对话为一男一女双人对话（约 180~220 词），dialogueLines 逐句拆分且与 dialogueTranscript 内容一致
- 五答的答案必须能在对话或三问的电脑回答中找到依据；三问的电脑回答要给出具体信息
- 词汇难度贴合高考 3500 词，话题贴近高中生生活
"""


def call_llm(base_url, api_key, model, topic, paper_id):
    user_prompt = f"主题：{topic}\n试卷ID：{paper_id}\n请命制这套模拟卷，只输出 JSON。"
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7,
    }).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def extract_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出中找不到 JSON 对象")
    return json.loads(text[start:end + 1])


def check(manifest, dialogue_lines):
    errors = []
    part_b = manifest.get("partB", {})
    part_c = manifest.get("partC", {})
    if len(part_b.get("threeQuestions", [])) != 3:
        errors.append("threeQuestions 必须正好 3 题")
    if len(part_b.get("fiveAnswers", [])) != 5:
        errors.append("fiveAnswers 必须正好 5 题")
    if len(part_c.get("keywords", [])) != 5:
        errors.append("partC.keywords 必须正好 5 个")
    for field in ("text",):
        if re.search(r"[()\[\]]", manifest.get("partA", {}).get(field, "")):
            errors.append(f"partA.{field} 含括号")
    if re.search(r"[()\[\]]", part_c.get("storyTranscript", "")):
        errors.append("partC.storyTranscript 含括号")
    if not dialogue_lines:
        errors.append("dialogueLines 为空")
    for q in part_b.get("threeQuestions", []):
        if not q.get("computerReplyTranscript") or not q.get("promptZh"):
            errors.append("threeQuestions 有题目缺少 promptZh/computerReplyTranscript")
    for q in part_b.get("fiveAnswers", []):
        if not q.get("questionEn"):
            errors.append("fiveAnswers 有题目缺少 questionEn")
    part_a_text = manifest.get("partA", {}).get("text", "")
    if not part_a_text or not part_c.get("storyTranscript"):
        errors.append("partA.text 或 partC.storyTranscript 为空")
    else:
        wc = len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", part_a_text))
        if not (95 <= wc <= 115):
            errors.append(f"partA.text 词数应为 95~115 词，实际 {wc} 词")
    return errors


def main():
    ap = argparse.ArgumentParser(description="AI 生成一套 CELST 模拟卷")
    ap.add_argument("--topic", required=True, help='主题，例如 "校园环保"')
    ap.add_argument("--id", required=True, dest="paper_id", help="试卷 ID，例如 celst-ai-001")
    ap.add_argument("--out", required=True, help="输出目录，例如 work/celst-ai-001")
    args = ap.parse_args()

    base_url = os.environ.get("LLM_BASE_URL", "").strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()
    missing = [n for n, v in (("LLM_BASE_URL", base_url), ("LLM_API_KEY", api_key),
                              ("LLM_MODEL", model)) if not v]
    if missing:
        print(f"错误：缺少环境变量 {', '.join(missing)}", file=sys.stderr)
        return 2

    print(f"正在调用 {model} 命制主题「{args.topic}」的模拟卷……")
    raw = call_llm(base_url, api_key, model, args.topic, args.paper_id)
    result = extract_json(raw)
    manifest = result["manifest"]
    dialogue_lines = result["dialogueLines"]
    manifest["id"] = args.paper_id
    # 规范化音频路径，避免模型编号出错导致题目与音频错配
    manifest["partA"]["modelAudio"] = "audio/partA.mp3"
    manifest["partB"]["dialogueAudio"] = "audio/partB_dialogue.mp3"
    manifest["partC"]["storyAudio"] = "audio/partC_story.mp3"
    for i, q in enumerate(manifest["partB"]["threeQuestions"], 1):
        q["computerReplyAudio"] = f"audio/partB_reply{i}.mp3"
    for i, q in enumerate(manifest["partB"]["fiveAnswers"], 1):
        q["questionAudio"] = f"audio/partB_q{i}.mp3"

    errors = check(manifest, dialogue_lines)
    if errors:
        for e in errors:
            print(f"校验失败：{e}", file=sys.stderr)
        return 1

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "dialogue_lines.json"), "w", encoding="utf-8") as f:
        json.dump(dialogue_lines, f, ensure_ascii=False, indent=2)
    print(f"已生成 {args.out}/manifest.json 与 dialogue_lines.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
