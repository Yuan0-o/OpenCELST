#!/usr/bin/env python3
"""将 ../celst/data/papers.json 中具备完整 Part A/B/C 时间轴的 40 套广东高考真题
转换为 OpenCELST 标准 JSON，同时输出到：
  - papers/real/<id>.json + papers/index.json
  - assets/papers/<id>.json + assets/papers/index.json
并移除旧的 3 个 AI 示例卷 papers/celst-ai-*.celst.zip。
"""
import json
import os
import re
import shutil
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_JSON = ROOT_DIR.parent / "celst" / "data" / "papers.json"
OUT_REAL_DIR = ROOT_DIR / "papers" / "real"
OUT_PAPERS_INDEX = ROOT_DIR / "papers" / "index.json"
OUT_ASSETS_DIR = ROOT_DIR / "assets" / "papers"

# 7 套缺失 Part B 三问中文提问提示的精准对照翻译表
MANUAL_3Q_ZH: dict[str, list[str]] = {
    "2018-B": [
        "你们有哪些活动？",
        "提问真的很难吗？",
        "我怎么加入这个社团？",
    ],
    "2017-E": [
        "你是从什么时候开始对丝绸历史感兴趣的？",
        "中国丝绸是怎么传播到其他国家的？",
        "丝绸行业的现状怎么样？",
    ],
    "2016-A": [
        "在大家庭中成长是什么感觉？",
        "最困难的部分是什么？",
        "弟弟妹妹比哥哥姐姐更幸运吗？",
    ],
    "2016-B": [
        "你十二岁的时候学校是什么样的？",
        "你觉得体育运动会保持不变吗？",
        "最大的变化将会是什么？",
    ],
    "2016-C": [
        "那是什么意思？",
        "作为老师，你是怎么使用这个系统的？",
        "学生们喜欢这种提交作业的方式吗？",
    ],
    "2016-D": [
        "你会做什么来让观众大笑？",
        "你是怎么成为一名喜剧演员的？",
        "你有什么成功的秘诀吗？",
    ],
    "2016-E": [
        "你从这门课程中学到了什么？",
        "你怎么知道女性在学习语言方面做得更好？",
        "他们的行为有哪些不同？",
    ],
}

# 2 套缺失五答参考答案的补齐
MANUAL_5A_REFS: dict[tuple[str, int], tuple[list[str], list[str]]] = {
    ("2019-B", 2): (
        [
            "More than 500 students and teachers.",
            "Over 500 students and teachers will participate in the race.",
        ],
        ["500", "students", "teachers"],
    ),
    ("2018-D", 4): (
        ["90% of the office area.", "90%."],
        ["90%", "office", "area"],
    ),
}

# 7 套缺失 Part C 梗概与关键词的精准补齐
MANUAL_PARTC_META: dict[str, dict] = {
    "2018-B": {
        "storyHintZh": "梗概：Tom 和朋友在偏僻山顶发现一个古老山洞，里面有珍贵壁画。Tom 拍下照片后，地震摧毁了山洞，照片成了唯一证明。",
        "keywords": [
            {"en": "explore", "zh": "探索"},
            {"en": "cave", "zh": "山洞"},
            {"en": "drawings", "zh": "壁画"},
            {"en": "camera", "zh": "相机"},
            {"en": "earthquake", "zh": "地震"},
        ],
    },
    "2017-E": {
        "storyHintZh": "梗概：年轻画家 Mary 急需用钱，将画以 500 美元卖给富人 Tom。银行职员发现支票误写成 5000 美元，Mary 主动退还，Tom 称赞她的诚实并将钱送给了她。",
        "keywords": [
            {"en": "painter", "zh": "画家"},
            {"en": "check", "zh": "支票"},
            {"en": "mistake", "zh": "错误"},
            {"en": "honesty", "zh": "诚实"},
            {"en": "accept", "zh": "接受"},
        ],
    },
    "2016-A": {
        "storyHintZh": "梗概：学校池塘里的两只鹅深受学生喜爱。Tom 听说厨师要杀了它们做圣诞晚餐，便想用大衣把鹅藏起来，被校长发现后说明原因，校长答应不杀鹅。",
        "keywords": [
            {"en": "pond", "zh": "池塘"},
            {"en": "geese", "zh": "鹅"},
            {"en": "coat", "zh": "外套"},
            {"en": "unfair", "zh": "不公平"},
            {"en": "promise", "zh": "承诺"},
        ],
    },
    "2016-B": {
        "storyHintZh": "梗概：Tom 第一次去纽约参加面试，因交通拥堵迟到一小时。获得第二次机会后，他在寒冬大雪中提前两小时到达，主管因其守时直接录用了他。",
        "keywords": [
            {"en": "interview", "zh": "面试"},
            {"en": "traffic", "zh": "交通"},
            {"en": "late", "zh": "迟到"},
            {"en": "early", "zh": "提前"},
            {"en": "trusted", "zh": "信任"},
        ],
    },
    "2016-C": {
        "storyHintZh": "梗概：Mary 很想买娃娃但家境贫困屡遭拒绝。生日夜她偷偷拿了妈妈钱包里的钱，次日发现妈妈亲手为她做了娃娃，她羞愧流泪并认错归还。",
        "keywords": [
            {"en": "doll", "zh": "娃娃"},
            {"en": "birthday", "zh": "生日"},
            {"en": "purse", "zh": "钱包"},
            {"en": "ashamed", "zh": "羞愧的"},
            {"en": "truth", "zh": "真相"},
        ],
    },
    "2016-D": {
        "storyHintZh": "梗概：Tom 开新车行驶时被一只鞋砸中车门，生气地质问光脚女孩。女孩无法说话并比划求助，Tom 发现轮椅旁的受伤男孩，将他抱回轮椅并送往医院。",
        "keywords": [
            {"en": "shoe", "zh": "鞋子"},
            {"en": "angry", "zh": "生气的"},
            {"en": "gestures", "zh": "手势"},
            {"en": "wheelchair", "zh": "轮椅"},
            {"en": "hospital", "zh": "医院"},
        ],
    },
    "2016-E": {
        "storyHintZh": "梗概：Mary 带爱犬去山上露营时不幸摔断腿，呼救无人回应。狗跑到公路上先拦车失败，后来躺在路中间翘起脚，终于拦下司机救了 Mary。",
        "keywords": [
            {"en": "camping", "zh": "露营"},
            {"en": "broke", "zh": "摔断"},
            {"en": "road", "zh": "公路"},
            {"en": "driver", "zh": "司机"},
            {"en": "recovered", "zh": "康复"},
        ],
    },
}

# 2017-A/B/C/D/F 精准手工清洗后的 Part C 元信息与干净英文独白起止标记
MANUAL_2017_PARTC: dict[str, dict] = {
    "2017-A": {
        "storyHintZh": "梗概：Tom 偷拿了一块珠宝想送给妈妈，妈妈批评教育了他。",
        "keywords": [
            {"en": "jewel", "zh": "珠宝"},
            {"en": "birthday party", "zh": "生日聚会"},
            {"en": "simply dressed", "zh": "穿着简朴"},
            {"en": "steal", "zh": "偷"},
            {"en": "break", "zh": "毁坏"},
        ],
        "start_marker": "Mary was not very rich",
        "end_marker": "returned the jewel.",
    },
    "2017-B": {
        "storyHintZh": "梗概：出租车司机 Tom 深夜接载了一位老人，满足了她的心愿。",
        "keywords": [
            {"en": "taxi", "zh": "出租车"},
            {"en": "old lady", "zh": "老妇人"},
            {"en": "downtown", "zh": "市区"},
            {"en": "move abroad", "zh": "移居国外"},
            {"en": "joy", "zh": "快乐"},
        ],
        "start_marker": "Tom was a taxi driver.",
        "end_marker": "a little moment of joy.",
    },
    "2017-C": {
        "storyHintZh": "梗概：Tom 想为家人赢得一个免费假期，历经曲折终于如愿以偿。",
        "keywords": [
            {"en": "competition", "zh": "比赛"},
            {"en": "free holiday", "zh": "免费假期"},
            {"en": "disappointed", "zh": "失望"},
            {"en": "website", "zh": "网站"},
            {"en": "happy", "zh": "高兴"},
        ],
        "start_marker": "Tom’s mother was very sick.",
        "end_marker": "won a free holiday.",
    },
    "2017-D": {
        "start_marker": "Mary is a eleven-year-old girl.",
        "end_marker": "proud of what she did.",
    },
    "2017-F": {
        "storyHintZh": "梗概：Tom 开车时碰了另一部车，留下了联系方式，随后收到车主的电话。",
        "keywords": [
            {"en": "in a hurry", "zh": "匆忙"},
            {"en": "hit", "zh": "碰"},
            {"en": "note", "zh": "便条"},
            {"en": "call", "zh": "电话"},
            {"en": "responsible", "zh": "负责任的"},
        ],
        "start_marker": "Tom was a young man",
        "end_marker": "if he were Tom.",
    },
}


def normalize_quotes(text: str) -> str:
    return (
        (text or "")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2014", " - ")
        .replace("\u2013", " - ")
        .replace("\u00a0", " ")
    )


def clean_english_passage(text: str) -> str:
    t = normalize_quotes(text)
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    t = re.sub(r"[\(\)\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def extract_topic(pb: dict) -> str:
    topic = (pb.get("topic") or "").strip()
    if topic:
        return topic
    vt = (pb.get("videoTitle") or "").strip()
    m = re.search(r"【Part\s*B】\s*[-–—:：]?\s*(.+)$", vt)
    if m:
        raw = m.group(1).strip()
        # 去掉末尾纯英文副标题
        cjk_part = re.match(r"^([\u4e00-\u9fff0-9A-Za-z·、，,\s]+?)(?:\s+[A-Za-z][A-Za-z\s'-]+)?$", raw)
        if cjk_part and re.search(r"[\u4e00-\u9fff]", cjk_part.group(1)):
            return cjk_part.group(1).strip(" -–—")
        return raw.strip(" -–—")
    return "情景对话"


def parse_vocab_hints(vocab: str) -> list[str]:
    v = (vocab or "").strip()
    if not v:
        return []
    v = re.sub(r"^生词[:：]\s*", "", v).strip()
    parts = [p.strip() for p in re.split(r"[;；\n]+", v) if p.strip()]
    return parts


def parse_keywords(raw_list: list) -> list[dict]:
    out = []
    for item in raw_list or []:
        s = str(item).strip()
        m = re.match(r"^(.+?)\s*[（(]([^()（）]*)[)）]\s*$", s)
        if m:
            en = normalize_quotes(m.group(1)).strip()
            zh = m.group(2).strip()
            if en and zh:
                out.append({"en": en, "zh": zh})
    return out[:5]


def slice_2017_monologue(raw: str, start_marker: str, end_marker: str) -> str:
    s = raw or ""
    idx_start = s.find(start_marker)
    if idx_start == -1:
        alt = normalize_quotes(start_marker)
        s_norm = normalize_quotes(s)
        idx_start = s_norm.find(alt)
        if idx_start != -1:
            s = s_norm
    if idx_start != -1:
        s = s[idx_start:]
    idx_end = s.find(end_marker)
    if idx_end == -1:
        alt_e = normalize_quotes(end_marker)
        s_norm = normalize_quotes(s)
        idx_end = s_norm.find(alt_e)
        if idx_end != -1:
            s = s_norm
    if idx_end != -1:
        s = s[: idx_end + len(end_marker)]
    return clean_english_passage(s)


def split_sentences_en(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    return parts


def clean_sample_retell(raw: str, fallback: str) -> str:
    t = normalize_quotes(raw or "").strip()
    if not t:
        return fallback
    t = re.sub(r"^Version\s+One[:：]\s*", "", t, flags=re.IGNORECASE).strip()
    # 截取 Version Two 之前
    m = re.search(r"\bVersion\s+Two[:：]", t, flags=re.IGNORECASE)
    if m:
        t = t[: m.start()].strip()
    t = re.sub(r"\s+", " ", t).strip()
    return t or fallback


def build_audio_urls(rel_path: str) -> list[str]:
    rel = rel_path.lstrip("/")
    return [
        f"https://cdn.jsdelivr.net/gh/caijizy2/celst@main/{rel}",
        f"https://raw.githubusercontent.com/caijizy2/celst/main/{rel}",
    ]


def convert_paper(raw: dict) -> tuple[dict, dict]:
    pid = raw["id"]
    year = int(raw["year"])
    pset = str(raw["set"])
    title = str(raw["title"]).strip()
    pa = raw["partA"]
    pb = raw["partB"]
    pc = raw["partC"]
    topic = extract_topic(pb)

    # --- Part A ---
    a_text = clean_english_passage(pa.get("passageClean") or pa.get("passage") or "")
    sents = [clean_english_passage(s) for s in (pa.get("sentences") or []) if clean_english_passage(s)]
    if not sents:
        sents = split_sentences_en(a_text)
    highlight = max(sents, key=len) if sents else ""
    a_tl = pa["timeline"]
    rec_start = float(a_tl["recStartSec"])
    rec_end = float(a_tl["recEndSec"])
    rec_dur = max(45.0, rec_end - rec_start)
    listen_end = float(a_tl["prepStartSec"])
    listen_start = round(max(0.0, listen_end - rec_dur), 2)
    rel_tag = str(pa.get("releaseTag") or "").strip()
    rel_asset = str(pa.get("releaseAsset") or "").strip()
    video_url = (
        f"https://github.com/caijizy2/celst/releases/download/{rel_tag}/{rel_asset}"
        if (rel_tag and rel_asset)
        else ""
    )
    bvid_str = str(pa.get("bvid") or "").strip()
    cid_int = int(pa["cid"]) if pa.get("cid") else None
    bili_page = int(pa.get("page") or 1)
    dur_ms = int(round(float(a_tl.get("duration") or pa.get("duration") or 0.0) * 1000))
    part_a = {
        "title": "Part A Reading Aloud（模仿朗读）",
        "fullScore": 20,
        "modelAudio": "audio/partA.mp3",
        "videoUrl": video_url,
        "bvid": bvid_str,
        "cid": cid_int,
        "biliPage": bili_page,
        "burnedInSubtitles": True,
        "listenStartSec": listen_start,
        "listenEndSec": round(listen_end, 2),
        "recStartSec": round(rec_start, 2),
        "recEndSec": round(rec_end, 2),
        "videoTimeline": {
            "listenStartSec": listen_start,
            "listenEndSec": round(listen_end, 2),
            "recStartSec": round(rec_start, 2),
            "recEndSec": round(rec_end, 2),
        },
        "text": a_text,
        "highlightSentence": highlight,
        "speakerHint": f"原真题视频 · {pa.get('wordCount') or len(a_text.split())} 词",
        "prepareSec": 60,
        "recordSec": max(45, int(round(rec_dur))),
    }
    if bvid_str:
        part_a["sourceBvid"] = bvid_str
        part_a["sourcePage"] = bili_page
        part_a["sourceUrl"] = f"https://www.bilibili.com/video/{bvid_str}?p={bili_page}"
        if cid_int is not None:
            part_a["sourceCid"] = cid_int
        vs_obj = {
            "provider": "bilibili",
            "mode": "single_stream",
            "hasAudioTrack": True,
            "bvid": bvid_str,
            "page": bili_page,
            "cacheKey": f"bili_{bvid_str}_{cid_int or bili_page}",
            "window": {
                "listenStartMs": int(round(listen_start * 1000)),
                "listenEndMs": int(round(listen_end * 1000)),
                "recordStartMs": int(round(rec_start * 1000)),
                "recordEndMs": int(round(rec_end * 1000)),
            },
        }
        if cid_int is not None:
            vs_obj["cid"] = cid_int
        if dur_ms > 0:
            vs_obj["durationMs"] = dur_ms
        if video_url:
            vs_obj["url"] = video_url
        part_a["videoSource"] = vs_obj

    # --- Part B ---
    b_tl = pb["timeline"]
    three_slots = b_tl["threeSlots"]
    five_slots = b_tl["fiveSlots"]
    role_prompt = (pb.get("rolePrompt") or "").strip()
    if not role_prompt:
        role_prompt = (
            "角色：你是Mary。\n"
            f"任务：(1) 与朋友Tom谈论「{topic}」的话题；\n"
            "(2) 根据谈话内容回答另一朋友的提问。"
        )
    b_audio_rel = str(pb.get("audioRelPath") or f"audio/{pid}/partB.m4a")
    b_audio_urls = build_audio_urls(b_audio_rel)

    first_5a_start = float(five_slots[0]["questionStartSec"])
    three_questions = []
    for i, q in enumerate(pb["threeQuestions"]):
        slot = three_slots[i]
        zh = (q.get("chinesePrompt") or "").strip()
        if not zh:
            zh = MANUAL_3Q_ZH[pid][i]
        reply_start = float(slot["recEndSec"])
        reply_end = float(slot["answerEndSec"])
        # 防止第 3 题回答把五答引导和第 1 题提前播出来
        if i == 2 and first_5a_start > reply_start + 5.0:
            reply_end = min(reply_end, first_5a_start)
        refs = [normalize_quotes(str(r)).strip() for r in (q.get("referenceAnswers") or []) if str(r).strip()]
        kps = [normalize_quotes(str(k)).strip() for k in (q.get("keywords") or []) if str(k).strip()]
        three_questions.append({
            "promptZh": zh,
            "prepareSec": 20,
            "recordSec": 10,
            "keyPoints": kps,
            "references": refs,
            "computerReplyAudio": f"audio/partB_reply{i + 1}.mp3",
            "computerReplyTranscript": normalize_quotes(q.get("computerAnswer") or "").strip(),
            "replyStartSec": round(reply_start, 2),
            "replyEndSec": round(reply_end, 2),
        })

    five_answers = []
    for i, q in enumerate(pb["fiveAnswers"]):
        slot = five_slots[i]
        refs = [normalize_quotes(str(r)).strip() for r in (q.get("referenceAnswers") or []) if str(r).strip()]
        kps = [normalize_quotes(str(k)).strip() for k in (q.get("keywords") or []) if str(k).strip()]
        if not refs and (pid, i + 1) in MANUAL_5A_REFS:
            refs, kps = MANUAL_5A_REFS[(pid, i + 1)]
        q_start = float(slot["questionStartSec"])
        q_end = float(slot["prepStartSec"])
        # 如果第 1 题 questionStartSec 被标注得过长（包含上一题结尾说明），限制在合理提问窗口内
        if q_end - q_start > 18.0:
            q_start = round(max(q_start, q_end - 12.0), 2)
        five_answers.append({
            "questionAudio": f"audio/partB_q{i + 1}.mp3",
            "questionEn": normalize_quotes(q.get("computerQuestion") or "").strip(),
            "prepareSec": 10,
            "recordSec": 10,
            "keyPoints": kps,
            "references": refs,
            "questionStartSec": round(q_start, 2),
            "questionEndSec": round(q_end, 2),
        })

    part_b = {
        "title": "Part B Role Play（角色扮演）",
        "fullScore": 16,
        "scenarioZh": role_prompt,
        "vocabHints": parse_vocab_hints(pb.get("vocab") or ""),
        "dialogueAudio": "audio/partB_dialogue.mp3",
        "audioUrls": b_audio_urls,
        "dialoguePlayCount": 1,
        "dialogueStartSec": 0.0,
        "dialogueEndSec": round(float(b_tl["dialogueEndSec"]), 2),
        "dialogueTranscript": normalize_quotes(pb.get("dialogueScript") or "").strip(),
        "threeQuestions": three_questions,
        "fiveAnswers": five_answers,
    }

    # --- Part C ---
    c_tl = pc["timeline"]
    c_dur = float(c_tl["duration"])
    plays_in_file = int(c_tl.get("playsInFile") or 1)
    if plays_in_file >= 2 and float(c_tl.get("secondPlayStartSec") or 0) > 0:
        c_first_start = 0.0
        c_first_end = round(float(c_tl["firstPlayEndSec"]), 2)
        c_second_start = round(float(c_tl["secondPlayStartSec"]), 2)
        c_second_end = round(c_dur, 2)
    else:
        c_first_start = 0.0
        c_first_end = round(float(c_tl.get("firstPlayEndSec") or c_dur), 2)
        c_second_start = 0.0
        c_second_end = c_first_end

    c_audio_rel = str(pc.get("audioRelPath") or f"audio/{pid}/partC.m4a")
    c_audio_urls = build_audio_urls(c_audio_rel)

    if pid in MANUAL_PARTC_META:
        story_hint_zh = MANUAL_PARTC_META[pid]["storyHintZh"]
        keywords = MANUAL_PARTC_META[pid]["keywords"]
        story_transcript = clean_english_passage(pc.get("storyScript") or "")
    elif pid in MANUAL_2017_PARTC:
        m = MANUAL_2017_PARTC[pid]
        story_hint_zh = m.get("storyHintZh") or (pc.get("summaryPrompt") or "").strip()
        if not story_hint_zh.startswith("梗概"):
            story_hint_zh = f"梗概：{story_hint_zh}"
        keywords = m.get("keywords") or parse_keywords(pc.get("keywordsPrompt") or [])
        story_transcript = slice_2017_monologue(
            pc.get("storyScript") or "",
            m["start_marker"],
            m["end_marker"],
        )
    else:
        raw_hint = (pc.get("summaryPrompt") or "").strip()
        story_hint_zh = raw_hint if raw_hint.startswith("梗概") else f"梗概：{raw_hint}"
        keywords = parse_keywords(pc.get("keywordsPrompt") or [])
        story_transcript = clean_english_passage(pc.get("storyScript") or "")

    raw_kps = [
        clean_english_passage(str(k))
        for k in (pc.get("keypoints") or [])
        if clean_english_passage(str(k))
    ]
    if pid in MANUAL_2017_PARTC or not raw_kps or len(raw_kps) > 12:
        sents_c = split_sentences_en(story_transcript)
        # 按 8-9 条合并为简洁英文要点
        step = max(1, (len(sents_c) + 8) // 9)
        raw_kps = [" ".join(sents_c[j : j + step]) for j in range(0, len(sents_c), step)]

    sample_answer = clean_sample_retell(pc.get("sampleRetell") or "", story_transcript)

    part_c = {
        "title": "Part C Retelling（故事复述）",
        "fullScore": 24,
        "storyHintZh": story_hint_zh,
        "keywords": keywords,
        "storyAudio": "audio/partC_story.mp3",
        "audioUrls": c_audio_urls,
        "firstPlayStartSec": c_first_start,
        "firstPlayEndSec": c_first_end,
        "secondPlayStartSec": c_second_start,
        "secondPlayEndSec": c_second_end,
        "storyTranscript": story_transcript,
        "playCount": 2,
        "prepareSec": 60,
        "recordSec": 120,
        "keyPoints": raw_kps,
        "sampleAnswer": sample_answer,
    }

    paper_obj = {
        "schemaVersion": 2,
        "id": pid,
        "title": title,
        "description": f"广东高考英语听说真题（{year}年 {pset}卷 · 话题：{topic}）",
        "partA": part_a,
        "partB": part_b,
        "partC": part_c,
    }

    index_entry = {
        "id": pid,
        "title": title,
        "url": f"papers/real/{pid}.json",
        "assetPath": f"assets/papers/{pid}.json",
        "topic": topic,
        "category": "real",
        "year": year,
        "set": pset,
        "hasPartAVideo": True,
        "isRealExam": True,
        "createdAt": f"{year}-03-01",
    }
    return paper_obj, index_entry


def validate_converted(paper: dict) -> list[str]:
    errs = []
    pid = paper.get("id", "?")
    pa = paper.get("partA", {})
    pb = paper.get("partB", {})
    pc = paper.get("partC", {})

    if not pa.get("text"):
        errs.append(f"{pid}: partA.text empty")
    elif re.search(r"[()\[\]]", pa["text"]):
        errs.append(f"{pid}: partA.text contains brackets")
    if not pa.get("bvid") or not pa.get("cid") or not pa.get("videoUrl"):
        errs.append(f"{pid}: partA missing bvid/cid/videoUrl")
    if not (0 <= pa["listenStartSec"] < pa["listenEndSec"]):
        errs.append(f"{pid}: partA invalid listen range")
    if not (pa["recStartSec"] < pa["recEndSec"]):
        errs.append(f"{pid}: partA invalid rec range")

    if not pb.get("scenarioZh"):
        errs.append(f"{pid}: partB.scenarioZh empty")
    if len(pb.get("audioUrls") or []) != 2:
        errs.append(f"{pid}: partB.audioUrls len != 2")
    if not (pb["dialogueStartSec"] < pb["dialogueEndSec"]):
        errs.append(f"{pid}: partB invalid dialogue range")
    t3 = pb.get("threeQuestions") or []
    if len(t3) != 3:
        errs.append(f"{pid}: partB.threeQuestions len={len(t3)}")
    else:
        for i, q in enumerate(t3):
            if not q.get("promptZh"):
                errs.append(f"{pid}: 3q[{i}] promptZh empty")
            if not q.get("computerReplyTranscript"):
                errs.append(f"{pid}: 3q[{i}] reply empty")
            if not (q["replyStartSec"] < q["replyEndSec"]):
                errs.append(f"{pid}: 3q[{i}] invalid reply range {q['replyStartSec']}..{q['replyEndSec']}")
    f5 = pb.get("fiveAnswers") or []
    if len(f5) != 5:
        errs.append(f"{pid}: partB.fiveAnswers len={len(f5)}")
    else:
        for i, q in enumerate(f5):
            if not q.get("questionEn"):
                errs.append(f"{pid}: 5a[{i}] questionEn empty")
            if not q.get("references"):
                errs.append(f"{pid}: 5a[{i}] references empty")
            if not (q["questionStartSec"] < q["questionEndSec"]):
                errs.append(f"{pid}: 5a[{i}] invalid question range {q['questionStartSec']}..{q['questionEndSec']}")

    if not pc.get("storyHintZh"):
        errs.append(f"{pid}: partC.storyHintZh empty")
    kws = pc.get("keywords") or []
    if len(kws) != 5 or any(not k.get("en") or not k.get("zh") for k in kws):
        errs.append(f"{pid}: partC.keywords invalid: {kws}")
    if not pc.get("storyTranscript"):
        errs.append(f"{pid}: partC.storyTranscript empty")
    elif re.search(r"[()\[\]]", pc["storyTranscript"]):
        errs.append(f"{pid}: partC.storyTranscript contains brackets")
    if re.search(r"[\u4e00-\u9fff]", pc.get("storyTranscript") or ""):
        errs.append(f"{pid}: partC.storyTranscript contains Chinese characters")
    if not (pc.get("keyPoints") or []):
        errs.append(f"{pid}: partC.keyPoints empty")
    if len(pc.get("audioUrls") or []) != 2:
        errs.append(f"{pid}: partC.audioUrls len != 2")
    return errs


def main() -> int:
    if not SRC_JSON.exists():
        raise FileNotFoundError(f"找不到数据源: {SRC_JSON}")

    data = json.loads(SRC_JSON.read_text(encoding="utf-8"))
    raw_papers = data["papers"]
    selected = [
        p
        for p in raw_papers
        if p.get("isComplete")
        and len((p.get("partB", {}).get("timeline") or {}).get("threeSlots") or []) == 3
        and len((p.get("partB", {}).get("timeline") or {}).get("fiveSlots") or []) == 5
    ]
    # 按年份倒序、卷别正序（2025-A .. 2016-E）
    selected.sort(key=lambda p: (-int(p["year"]), str(p["set"])))

    if len(selected) != 40:
        raise AssertionError(f"预期筛选出 40 套真题，实际得到 {len(selected)} 套")

    # 清理旧目录和旧 AI 示例卷
    for d in (OUT_REAL_DIR, OUT_ASSETS_DIR):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    for old_zip in (ROOT_DIR / "papers").glob("celst-ai-*.celst.zip"):
        old_zip.unlink()
        print(f"已移除旧 AI 示例卷: {old_zip.relative_to(ROOT_DIR)}")

    index_entries = []
    all_errors = []
    for raw in selected:
        paper_obj, idx_entry = convert_paper(raw)
        errs = validate_converted(paper_obj)
        all_errors.extend(errs)
        payload = json.dumps(paper_obj, ensure_ascii=False, indent=2)
        (OUT_REAL_DIR / f"{paper_obj['id']}.json").write_text(payload, encoding="utf-8")
        (OUT_ASSETS_DIR / f"{paper_obj['id']}.json").write_text(payload, encoding="utf-8")
        index_entries.append(idx_entry)

    idx_payload = json.dumps(index_entries, ensure_ascii=False, indent=2)
    OUT_PAPERS_INDEX.write_text(idx_payload, encoding="utf-8")
    (OUT_ASSETS_DIR / "index.json").write_text(idx_payload, encoding="utf-8")

    if all_errors:
        print(f"校验发现 {len(all_errors)} 处错误：")
        for e in all_errors:
            print("  -", e)
        return 1

    print(f"成功转换并校验 {len(index_entries)} 套真题，0 错误！")
    print(f"  - papers/real/*.json + papers/index.json")
    print(f"  - assets/papers/*.json + assets/papers/index.json")
    total_kb = sum(p.stat().st_size for p in OUT_ASSETS_DIR.glob("*.json")) / 1024
    print(f"  - assets/papers 总大小: {total_kb:.1f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
