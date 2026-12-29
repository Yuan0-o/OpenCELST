#!/usr/bin/env python3
"""Seed the persistent VPS online question bank (`server/data/online_bank/`).

Creates 4 real, non-builtin-48 Guangdong-CELST-standard full `.zip` exams AND
12 real module-only `.zip` packages (4 `part_a`, 4 `part_b`, 4 `part_c`), using:
  - Curated Schema v2 scripts across `basic`, `standard`, `advanced`, `challenge`
  - Real Edge-TTS Neural English audio via `tools/tts_packager.py`
  - Distinct 1-to-1 bound online video URLs via `server.video_resolver`
  - Full `validate_pack.validate(...)` verification on all 4 full + 12 module ZIPs

Idempotent: skips any item whose valid `.zip` already exists and is referenced in
`manifest.json`. Run on VPS with `server/.venv/bin/python tools/seed_online_bank.py`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from server import online_bank, part_a_video, secret_vault, video_resolver  # noqa: E402
import validate_pack  # noqa: E402

try:
    secret_vault.load_runtime_env()
except Exception as exc:  # pragma: no cover - graceful local fallback
    print(f"[seed_online_bank] load_runtime_env skipped: {exc}", flush=True)


SEED_SPECS: list[dict[str, Any]] = [
    {
        "id": "bank-001",
        "title": "校园太阳能温室",
        "topic": "校园太阳能温室",
        "difficulty": "basic",
        "difficulty_label": "基础入门",
        "video_query": "greenhouse plants sunlight garden",
        "partA": {
            "text": (
                "On the sunny rooftop of our school, students built a small solar-powered greenhouse last spring. "
                "Clear glass panels let warm sunlight enter during the day and keep the air inside gentle and steady. "
                "Simple sensors measure the heat and soil moisture every ten minutes, sending alerts to a tablet in the science lab. "
                "When the room gets too warm, quiet fans open small vents automatically so fresh breeze can flow through. "
                "Every Friday afternoon, club members water the tomatoes, herbs, and lettuce together before sharing the harvest with the school canteen. "
                "The project teaches practical green energy skills in a joyful way."
            ),
        },
        "partB": {
            "scenarioZh": "角色：你是李华，正在向来访的交换生 Mary 介绍学校的太阳能温室社团。",
            "dialogue": [
                {"speaker": "M", "text": "Hi Mary! Welcome to our school rooftop greenhouse. We started this project to grow fresh vegetables using clean solar energy."},
                {"speaker": "F", "text": "That sounds amazing! When did your club begin building it?"},
                {"speaker": "M", "text": "We designed it in February and finished building it last April. Our physics teacher helped us install the solar panels on the south wall."},
                {"speaker": "F", "text": "Do you have to water the plants by hand every day?"},
                {"speaker": "M", "text": "Not every day. Soil sensors check the moisture automatically, and a small pump runs in the morning. We only visit on Friday afternoons to inspect the leaves and pick ripe tomatoes."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们在温室里主要种什么蔬菜？",
                    "referenceQuestions": ["What vegetables do you mainly grow in the greenhouse?"],
                    "computerReplyTranscript": "We mainly grow tomatoes, lettuce, and some fresh herbs.",
                },
                {
                    "promptZh": "这个温室项目每个月需要多少电费？",
                    "referenceQuestions": ["How much electricity does the greenhouse cost each month?"],
                    "computerReplyTranscript": "Almost nothing, because the rooftop solar panels supply all the power.",
                },
                {
                    "promptZh": "新生怎样才能加入温室社团？",
                    "referenceQuestions": ["How can new students join the greenhouse club?"],
                    "computerReplyTranscript": "They can sign up at the science lab every Tuesday after school.",
                },
            ],
            "fiveAnswers": [
                {"questionEn": "When did the club finish building the greenhouse?", "referenceAnswers": ["Last April."]},
                {"questionEn": "Who helped install the solar panels?", "referenceAnswers": ["Their physics teacher."]},
                {"questionEn": "How often do the soil sensors check moisture?", "referenceAnswers": ["Every ten minutes."]},
                {"questionEn": "When do club members visit the rooftop to inspect the leaves?", "referenceAnswers": ["On Friday afternoons."]},
                {"questionEn": "Where does the club share the harvested vegetables?", "referenceAnswers": ["With the school canteen."]},
            ],
        },
        "partC": {
            "summaryZh": "中学生林涛把阳台闲置的旧花盆改成太阳能育苗箱，经过一次暴雨抢救后，终于在校园科技节获奖。",
            "storyTranscript": (
                "Last autumn, Lin Tao noticed several unused plastic pots behind his family's balcony. "
                "Inspired by his biology class, he decided to build a tiny solar seedling box for his school science fair. "
                "He bought a small solar panel online and connected it to a quiet fan and a soft LED strip. "
                "During the first week, the seeds sprouted faster than he expected. "
                "However, one Friday evening a sudden rainstorm swept across the city. "
                "Lin Tao rushed home from the library and found water leaking near the battery box. "
                "Instead of giving up, he moved the tray indoors, dried every wire with a hairdryer, and sealed the corners with waterproof tape. "
                "Two weeks later, the green seedlings looked strong and healthy. "
                "At the science fair, judges praised his creative recycling idea and careful problem-solving, awarding him first prize."
            ),
            "referencePoints": [
                "Lin Tao used unused balcony pots to make a solar seedling box.",
                "He connected a small solar panel to a fan and an LED strip.",
                "A sudden rainstorm leaked water near the battery box.",
                "He dried the wires and sealed the corners with waterproof tape.",
                "Judges gave him first prize for recycling and problem-solving.",
            ],
        },
    },
    {
        "id": "bank-002",
        "title": "滨海红树林步道修复",
        "topic": "滨海红树林步道修复",
        "difficulty": "standard",
        "difficulty_label": "标准实战",
        "video_query": "mangrove forest coastline nature boardwalk",
        "partA": {
            "text": (
                "Along the southern coast, wooden boardwalks wind gently above quiet mangrove wetlands. "
                "For years, strong summer typhoons damaged loose planks and pushed plastic waste deep into the tangled roots. "
                "Last winter, local engineers joined hands with high school volunteers to restore a two-kilometer section carefully. "
                "They lifted every recycled beam by hand so heavy machines would never disturb the mudflats or young crabs below. "
                "Small signs along the route explain how mangrove forests absorb carbon and shelter migratory birds each season. "
                "Today, families walk here at sunset to breathe salty air and admire living coastal protection."
            ),
        },
        "partB": {
            "scenarioZh": "角色：你是社区生态志愿者陈晨，向记者 Emma 介绍红树林步道修复工程。",
            "dialogue": [
                {"speaker": "M", "text": "Good morning, Emma. This new mangrove boardwalk officially reopened to the public last Saturday."},
                {"speaker": "F", "text": "It looks really sturdy! Why did the team avoid using heavy construction trucks?"},
                {"speaker": "M", "text": "Heavy trucks would crush the soft mudflats and disturb thousands of small crabs and baby fish living between the roots."},
                {"speaker": "F", "text": "How long did the restoration take from start to finish?"},
                {"speaker": "M", "text": "It took roughly four months. More than sixty student volunteers helped collect driftwood and fasten recycled wooden boards every weekend."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "这些回收木板能抵御强台风吗？",
                    "referenceQuestions": ["Can these recycled wooden boards resist strong typhoons?"],
                    "computerReplyTranscript": "Yes, they are bolted tightly to raised concrete pillars designed for high tides.",
                },
                {
                    "promptZh": "游客在步道上应该遵守哪些规定？",
                    "referenceQuestions": ["What rules should visitors follow on the boardwalk?"],
                    "computerReplyTranscript": "Please stay on the wooden path and never drop litter into the wetland.",
                },
                {
                    "promptZh": "今年秋季还会举办观鸟活动吗？",
                    "referenceQuestions": ["Will there be any bird-watching activities this autumn?"],
                    "computerReplyTranscript": "Yes, free guided tours start every Sunday morning in October.",
                },
            ],
            "fiveAnswers": [
                {"questionEn": "When did the mangrove boardwalk reopen to the public?", "referenceAnswers": ["Last Saturday."]},
                {"questionEn": "Why did the team avoid heavy construction trucks?", "referenceAnswers": ["To protect the mudflats, crabs, and baby fish."]},
                {"questionEn": "How long did the restoration project take?", "referenceAnswers": ["Roughly four months."]},
                {"questionEn": "How many student volunteers participated?", "referenceAnswers": ["More than sixty."]},
                {"questionEn": "What did volunteers collect every weekend?", "referenceAnswers": ["Driftwood."]},
            ],
        },
        "partC": {
            "summaryZh": "摄影爱好者周宁在台风过后发现红树林缠满废渔网，召集邻里与退休渔民清理，一月后拍到回归的珍稀白鹭。",
            "storyTranscript": (
                "Zhou Ning loved taking sunrise photos near the mangrove bay outside her hometown. "
                "The morning after a fierce typhoon, she walked down to the water expecting peaceful golden light. "
                "Instead, she was shocked to see torn fishing nets tangled around dozens of young mangrove trees. "
                "Without hesitation, she posted clear photos in a local community group and invited neighbors to help clean up. "
                "Early the next Sunday, twenty residents arrived wearing boots and gloves, including two retired fishermen who brought sharp cutting tools. "
                "Working carefully at low tide, they freed every trapped branch and filled fifteen large sacks with waste. "
                "A month later, when Zhou Ning returned with her camera at dawn, the trees looked lively again. "
                "To her delight, a flock of rare white herons had settled quietly among the branches, giving her the most meaningful photo she had ever taken."
            ),
            "referencePoints": [
                "After a typhoon, Zhou Ning found torn fishing nets on young mangrove trees.",
                "She posted photos in a community group to organize a cleanup.",
                "Twenty residents including two retired fishermen joined on Sunday.",
                "They freed trapped branches at low tide and collected fifteen sacks of waste.",
                "A month later, rare white herons returned to the healthy trees.",
            ],
        },
    },
    {
        "id": "bank-003",
        "title": "深夜社区图书漂流",
        "topic": "深夜社区图书漂流",
        "difficulty": "advanced",
        "difficulty_label": "进阶突破",
        "video_query": "cozy library books reading evening light",
        "partA": {
            "text": (
                "Hidden beside a quiet subway exit, an old telephone booth has been transformed into a round-the-clock community book exchange. "
                "Rather than locking its glass door at nine o'clock, neighborhood volunteers fitted it with motion-activated warm lights and neat cedar shelves. "
                "Commuters finishing late shifts often pause beneath the glowing roof to borrow a novel or leave behind a well-loved travel journal. "
                "Inside the front cover of each volume, previous readers tuck brief handwritten notes recommending quiet cafes or favorite chapters. "
                "Although no deposit or barcode scanner exists, almost ninety-five percent of borrowed books steadily find their way back. "
                "Trust turns a tiny corner into a shared living room."
            ),
        },
        "partB": {
            "scenarioZh": "角色：你是夜间图书角发起人周明，接受电台主持人 Grace 的电话采访。",
            "dialogue": [
                {"speaker": "M", "text": "Thanks for having me, Grace. We turned the empty booth near Line 4 into a 24-hour book exchange about eight months ago."},
                {"speaker": "F", "text": "Were you ever worried that books might disappear without a registration system?"},
                {"speaker": "M", "text": "At first, yes. During the opening week twelve books vanished, so we added a friendly chalk note asking borrowers to treat each copy like a neighbor's gift. Surprisingly, over ninety percent came back within three weeks."},
                {"speaker": "F", "text": "What kinds of readers usually stop by after midnight?"},
                {"speaker": "M", "text": "Mostly hospital nurses, delivery riders, and university students walking home after late library sessions. They really appreciate the soft yellow light."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "社区居民可以捐赠哪些类型的旧书？",
                    "referenceQuestions": ["What types of used books can residents donate?"],
                    "computerReplyTranscript": "Novels, history books, and clean children's stories are always welcome, while outdated textbooks are politely declined.",
                },
                {
                    "promptZh": "遇到雨雪天气，图书角怎么防潮？",
                    "referenceQuestions": ["How do you protect the books from damp weather?"],
                    "computerReplyTranscript": "We sealed the door edges with rubber strips and check the shelves every Wednesday.",
                },
                {
                    "promptZh": "你们打算把这种模式推广到其他地铁站吗？",
                    "referenceQuestions": ["Do you plan to expand this model to other subway stations?"],
                    "computerReplyTranscript": "Yes, two neighboring districts have already asked to build similar booths next spring.",
                },
            ],
            "fiveAnswers": [
                {"questionEn": "How long ago did the 24-hour book exchange open?", "referenceAnswers": ["About eight months ago."]},
                {"questionEn": "How many books went missing during the opening week?", "referenceAnswers": ["Twelve books."]},
                {"questionEn": "What percentage of books returned within three weeks?", "referenceAnswers": ["Over ninety percent."]},
                {"questionEn": "Who mostly visits the booth after midnight?", "referenceAnswers": ["Hospital nurses, delivery riders, and university students."]},
                {"questionEn": "What note did they add to encourage borrowers to return books?", "referenceAnswers": ["A chalk note asking them to treat each copy like a neighbor's gift."]},
            ],
        },
        "partC": {
            "summaryZh": "准备考研的林溪深夜去图书亭换书，连续收到匿名鼓励便签，考完试后发现了写纸条人的真正身份。",
            "storyTranscript": (
                "While preparing for her graduate entrance exam, Lin Xi returned from the library after eleven every night. "
                "Her favorite habit was stopping by the illuminated community book booth near the station. "
                "One foggy Tuesday, she borrowed an old collection of essays and discovered a pale yellow sticky note inside chapter three. "
                "Written in neat pencil, it read: Take a slow breath; quiet persistence always pays off. "
                "Feeling deeply encouraged, she left a thank-you reply inside the book when she returned it the following week. "
                "Over the next two months, the pair exchanged cheerful notes on exam stress, hot soup, and snowy mornings without ever meeting. "
                "The day after her final exam, Lin Xi placed a small box of jasmine tea on the shelf alongside a farewell card. "
                "As she turned to leave, a smiling elderly night-shift security guard walked up holding a familiar pencil and thanked her for brightening his lonely winters."
            ),
            "referencePoints": [
                "Lin Xi visited the late-night book booth while preparing for her exam.",
                "She found an encouraging yellow sticky note inside a borrowed book.",
                "She replied and exchanged anonymous notes for two months.",
                "After her final exam, she left jasmine tea and a farewell card.",
                "The anonymous writer turned out to be an elderly night-shift security guard.",
            ],
        },
    },
    {
        "id": "bank-004",
        "title": "传统窑炉陶艺保护",
        "topic": "传统窑炉陶艺保护",
        "difficulty": "challenge",
        "difficulty_label": "极限挑战",
        "video_query": "pottery ceramic wheel artisan workshop",
        "partA": {
            "text": (
                "Nestled in a misty valley of northern Guangdong, a century-old dragon kiln still breathes faint wood smoke before dawn. "
                "Unlike computerized electric ovens that maintain identical temperatures effortlessly, wood-fired ceramics depend entirely on subtle changes in wind direction and flame color. "
                "Master potters listen carefully to the crackling pine logs and adjust brick vents every hour for three sleepless nights. "
                "When the kiln finally cools, ash drifting naturally across each clay bowl produces unexpected jade and amber glazes that machines can never replicate. "
                "Today, young industrial designers collaborate with elderly artisans to catalog firing rhythms digitally while preserving the unpredictable warmth of handmade craft."
            ),
        },
        "partB": {
            "scenarioZh": "角色：你是传统陶瓷研究员沈远，与国际纪录片导演 Sophia 探讨龙窑数字化保护。",
            "dialogue": [
                {"speaker": "M", "text": "Welcome to the dragon kiln, Sophia. Firing this brick tunnel once requires nearly four tons of pine wood and seventy-two hours of nonstop teamwork."},
                {"speaker": "F", "text": "Seventy-two hours? That sounds exhausting. What role do the digital heat sensors play if masters still read the flames by eye?"},
                {"speaker": "M", "text": "The sensors never replace judgment. Instead, they record subtle temperature curves at six different chambers so apprentices can review exactly how wind shifts affected the ash glaze after the kiln cools."},
                {"speaker": "F", "text": "Wait, if younger artists can study those charts, why did the last firing still lose nearly twenty percent of its bowls?"},
                {"speaker": "M", "text": "That's the paradox of wood firing. Unexpected humidity lowered the draft in the upper chamber, yet that very slight drop gave the surviving teacups an extraordinarily rare olive sheen."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "这些陶艺学徒通常需要学习多少年才能独立控火？",
                    "referenceQuestions": ["How many years do apprentices usually need before managing the fire independently?"],
                    "computerReplyTranscript": "At least five to six years, because seasonal humidity changes the kiln's behavior dramatically.",
                },
                {
                    "promptZh": "纪录片团队能否在下次开窑前进入现场拍摄？",
                    "referenceQuestions": ["Can the documentary crew film inside before the kiln opens next time?"],
                    "computerReplyTranscript": "Yes, as long as everyone stays behind the safety line when temperatures exceed sixty degrees.",
                },
                {
                    "promptZh": "你们如何确保柴烧产生的烟雾符合现代环保标准？",
                    "referenceQuestions": ["How do you ensure the wood smoke meets modern environmental standards?"],
                    "computerReplyTranscript": "We installed multi-stage smoke scrubbers at the chimney base and only burn certified deadwood pine.",
                },
            ],
            "fiveAnswers": [
                {"questionEn": "How much pine wood is needed for a single firing?", "referenceAnswers": ["Nearly four tons."]},
                {"questionEn": "How many chambers do the digital sensors monitor?", "referenceAnswers": ["Six different chambers."]},
                {"questionEn": "Why did the sensors NOT replace the masters' judgment?", "referenceAnswers": ["They only record temperature curves for apprentices to review afterward."]},
                {"questionEn": "What percentage of bowls were lost in the last firing?", "referenceAnswers": ["Nearly twenty percent."]},
                {"questionEn": "What caused the drop in draft in the upper chamber?", "referenceAnswers": ["Unexpected humidity."]},
            ],
        },
        "partC": {
            "summaryZh": "青年陶艺师林澈试图用电脑曲线完全复制祖父的柴烧茶盏，屡败后在停电夜烧中领悟了手工火焰的不可替代性。",
            "storyTranscript": (
                "After graduating from a design academy in Shanghai, Lin Che returned home hoping to modernize his grandfather's fragile dragon kiln. "
                "Convinced that precise math could eliminate wasted bowls, he spent six months drafting strict hourly temperature charts and installing electronic alarms. "
                "Yet every experimental firing turned out strangely lifeless: the glazes looked smooth and uniform, lacking the luminous depth collectors cherished. "
                "Frustrated, Lin Che invited his grandfather to supervise one last winter firing. "
                "Halfway through the second night, heavy sleet knocked out the village power grid, silencing every digital monitor and alarm in an instant. "
                "Rather than halting the firing, the old master calmly handed Lin Che a handful of dry pine splints, telling him to judge heat by the glow between the bricks and the scent of the air. "
                "By dawn, relying strictly on ear and eye, they pulled the embers just in time. "
                "Three days later, the cooled chambers revealed bowls flecked with shimmering silver and deep amber, far richer than any computer had produced. "
                "From that morning on, Lin Che used his sensors as quiet diaries rather than strict commands."
            ),
            "referencePoints": [
                "Lin Che returned from Shanghai to modernize the kiln with strict temperature charts.",
                "His precise firings looked lifeless and lacked deep natural glaze.",
                "A winter sleet storm knocked out power and silenced the digital monitors.",
                "His grandfather guided him to judge heat by flame glow, sound, and scent.",
                "They achieved richer bowls and learned to treat sensors as diaries rather than commands.",
            ],
        },
    },
]


def _make_manifest(spec: dict[str, Any], *, section: str = "full") -> dict[str, Any]:
    pid = spec["id"] if section == "full" else f"{spec['id']}-{section}"
    m: dict[str, Any] = {
        "schemaVersion": 2,
        "id": pid,
        "title": spec["title"] if section == "full" else f"{spec['title']} · {section.upper().replace('_', ' ')}",
        "description": f"在线精选（{spec['difficulty_label']} · {spec['topic']}）",
        "difficulty": spec["difficulty"],
        "topic": spec["topic"],
        "isModule": section != "full",
        "section": section,
    }
    if section in ("full", "part_a"):
        m["partA"] = {
            "title": "Part A Reading Aloud",
            "fullScore": 20,
            "modelAudio": "media/partA/audio.mp3",
            "text": spec["partA"]["text"],
            "burnedInSubtitles": False,
            "recordSec": 60,
        }
    if section in ("full", "part_b"):
        pb = spec["partB"]
        three_qs = []
        for i, q in enumerate(pb["threeQuestions"], 1):
            refs = list(q.get("references") or q.get("referenceQuestions") or [])
            three_qs.append({
                "promptZh": q["promptZh"],
                "references": refs,
                "referenceQuestions": refs,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
                "computerReplyTranscript": q["computerReplyTranscript"],
                "computerReplyAudio": f"media/partB/reply{i}.mp3",
            })
        five_as = []
        for i, q in enumerate(pb["fiveAnswers"], 1):
            refs = list(q.get("references") or q.get("referenceAnswers") or [])
            five_as.append({
                "questionEn": q["questionEn"],
                "questionAudio": f"media/partB/question{i}.mp3",
                "references": refs,
                "referenceAnswers": refs,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
            })
        m["partB"] = {
            "title": "Part B Role Play",
            "fullScore": 16,
            "scenarioZh": pb["scenarioZh"],
            "dialoguePlayCount": 2,
            "dialogueAudio": "media/partB/dialogue.mp3",
            "threeQuestions": three_qs,
            "fiveAnswers": five_as,
        }
    if section in ("full", "part_c"):
        pc = spec["partC"]
        key_pts = list(pc.get("keyPoints") or pc.get("referencePoints") or [])
        keywords = list(pc.get("keywords") or _derive_keywords(pc["storyTranscript"], spec["topic"]))
        hint_zh = str(pc.get("storyHintZh") or pc.get("summaryZh") or "").strip()
        m["partC"] = {
            "title": "Part C Story Retelling",
            "fullScore": 24,
            "storyHintZh": hint_zh,
            "summaryZh": hint_zh,
            "keywords": keywords,
            "storyAudio": "media/partC/story.mp3",
            "storyTranscript": pc["storyTranscript"],
            "keyPoints": key_pts,
            "referencePoints": key_pts,
            "recordSec": 120,
        }
    return m


def _derive_keywords(transcript: str, topic: str) -> list[str]:
    import re
    words = re.findall(r"[A-Za-z][A-Za-z'-]{3,}", transcript or "")
    stop = {
        "that", "this", "with", "from", "have", "were", "been", "they", "their",
        "when", "where", "which", "while", "about", "after", "before", "into",
        "over", "under", "more", "than", "then", "also", "just", "only", "very",
        "could", "would", "should", "through", "again", "every", "some", "many",
    }
    picked: list[str] = []
    seen: set[str] = set()
    for w in words:
        wl = w.lower()
        if wl in stop or wl in seen:
            continue
        seen.add(wl)
        picked.append(w)
        if len(picked) >= 5:
            break
    return picked or [topic or "story"]


def _build_dialogue_lines(spec: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"speaker": turn["speaker"], "text": turn["text"]}
        for turn in spec["partB"]["dialogue"]
    ]


async def _pick_unique_video(query: str, used_urls: set[str]) -> dict[str, Any]:
    try:
        res = await video_resolver.resolve_stock_clips(query=query, count=6, min_duration=35.0)
        clips = list((res or {}).get("clips") or [])
        for c in clips:
            url = str(c.get("url") or c.get("stream_url") or "").strip()
            if url and url not in used_urls:
                used_urls.add(url)
                poster = str(c.get("posterUrl") or c.get("poster_url") or c.get("thumbnail") or "")
                fallback = str(c.get("fallbackUrl") or c.get("fallback_url") or "")
                provider = str(c.get("provider") or c.get("source") or "pexels")
                asset_id = str(c.get("assetId") or c.get("asset_id") or "")
                duration_sec = float(c.get("durationSec") or c.get("duration_sec") or 0.0)
                normalized_clip = {
                    **c,
                    "url": url,
                    "poster_url": poster,
                    "fallback_url": fallback,
                    "source": provider,
                    "asset_id": asset_id,
                    "duration_sec": duration_sec,
                }
                return {
                    "clips": [normalized_clip],
                    "video_source": str(res.get("source") or provider or "stock"),
                    "video_url": url,
                    "poster_url": poster,
                    "source_label": provider.capitalize() if provider else "在线视频",
                }
    except Exception as exc:
        print(f"[seed_online_bank] video resolve warning ({query}): {exc}", flush=True)
    return {
        "clips": [],
        "video_source": "gradient_fallback",
        "video_url": "",
        "poster_url": "",
        "source_label": "在线题库",
    }


async def _run_tts_pack(work_dir: Path, staged_dir: Path, topic: str) -> Path:
    cmd = [
        sys.executable,
        str(REPO_ROOT / "tools" / "tts_packager.py"),
        "--in",
        str(work_dir),
        "--topic",
        topic,
        "--papers-dir",
        str(staged_dir),
        "--section",
        "full",
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out_bytes, _ = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"tts_packager failed (rc={proc.returncode}): "
            + out_bytes.decode("utf-8", "replace")[-500:]
        )
    zips = list(staged_dir.glob("*.zip"))
    if not zips:
        raise RuntimeError("tts_packager produced no zip")
    return zips[0]


def _extract_part_zip(full_zip: Path, section: str, spec: dict[str, Any], out_zip: Path) -> None:
    prefix = {
        "part_a": "media/partA/",
        "part_b": "media/partB/",
        "part_c": "media/partC/",
    }[section]
    with zipfile.ZipFile(full_zip, "r") as zin:
        full_m = json.loads(zin.read("manifest.json").decode("utf-8"))
        mod_m = _make_manifest(spec, section=section)
        if section == "part_a":
            mod_m["partA"] = dict(full_m["partA"])
        elif section == "part_b":
            mod_m["partB"] = dict(full_m["partB"])
        elif section == "part_c":
            mod_m["partC"] = dict(full_m["partC"])
        tmp_zip = out_zip.with_suffix(".zip.tmp")
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            zout.writestr("manifest.json", json.dumps(mod_m, ensure_ascii=False, indent=2).encode("utf-8"))
            for info in zin.infolist():
                if info.filename.startswith(prefix):
                    zout.writestr(info, zin.read(info.filename))
        os.replace(tmp_zip, out_zip)
    errs = validate_pack.validate(str(out_zip))
    if errs:
        raise RuntimeError(f"validate_pack failed for module {out_zip}: {errs}")


async def seed_bank(out_dir: Path, *, force: bool = False) -> dict[str, Any]:
    bank = online_bank.OnlineBankManager(out_dir)
    existing_manifest = bank._load_manifest_locked() if not force else {"version": 1, "items": []}
    existing_by_id = {
        str(item.get("id")): item
        for item in (existing_manifest.get("items") or [])
        if isinstance(item, dict) and item.get("id")
    }
    used_video_urls: set[str] = {
        str(item.get("video_url") or "")
        for item in existing_by_id.values()
        if item.get("video_url")
    }

    final_items: list[dict[str, Any]] = []

    for spec in SEED_SPECS:
        sid = spec["id"]
        full_fn = f"{sid}.zip"
        full_zip = out_dir / "full" / full_fn
        part_files = {
            "part_a": out_dir / "part_a" / f"{sid}-part_a.zip",
            "part_b": out_dir / "part_b" / f"{sid}-part_b.zip",
            "part_c": out_dir / "part_c" / f"{sid}-part_c.zip",
        }

        all_exist = (
            not force
            and full_zip.is_file()
            and all(p.is_file() for p in part_files.values())
            and sid in existing_by_id
            and all(f"{sid}-{sec}" in existing_by_id for sec in part_files)
            and not validate_pack.validate(str(full_zip))
        )
        if all_exist:
            print(f"[seed_online_bank] skip existing {sid}", flush=True)
            final_items.append(existing_by_id[sid])
            for sec in ("part_a", "part_b", "part_c"):
                final_items.append(existing_by_id[f"{sid}-{sec}"])
            continue

        print(f"[seed_online_bank] building {sid} ({spec['topic']}) ...", flush=True)
        prefetched = await _pick_unique_video(spec["video_query"], used_video_urls)
        with tempfile.TemporaryDirectory(prefix=f"oc-bank-{sid}-") as tmp:
            tpath = Path(tmp)
            work_dir = tpath / "work"
            staged_dir = tpath / "staged"
            work_dir.mkdir(parents=True, exist_ok=True)
            staged_dir.mkdir(parents=True, exist_ok=True)

            manifest = _make_manifest(spec, section="full")
            pa_dir = tpath / "partA"
            pa_meta = await part_a_video.build_part_a_audio_and_playlist(
                part_a_text=spec["partA"]["text"],
                out_dir=pa_dir,
                prefetched=prefetched,
            )
            manifest["partA"]["videoSource"] = pa_meta["video_source"]
            manifest["partA"]["subtitles"] = pa_meta["subtitles"]
            manifest["partA"]["recordSec"] = int(round(pa_meta["duration_sec"]))

            (work_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            (work_dir / "dialogue_lines.json").write_text(
                json.dumps(_build_dialogue_lines(spec), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            staged_full = await _run_tts_pack(work_dir, staged_dir, spec["topic"])

            tmp_full = full_zip.with_suffix(".zip.tmp")
            with zipfile.ZipFile(staged_full, "r") as zin, zipfile.ZipFile(tmp_full, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    if info.filename in ("manifest.json", "media/partA/audio.mp3"):
                        continue
                    zout.writestr(info, zin.read(info.filename))
                zout.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                zout.write(pa_meta["audio_path"], arcname="media/partA/audio.mp3")
            os.replace(tmp_full, full_zip)

            errs = validate_pack.validate(str(full_zip))
            if errs:
                raise RuntimeError(f"validate_pack failed for {full_zip}: {errs}")

            for sec, ppath in part_files.items():
                _extract_part_zip(full_zip, sec, spec, ppath)

        import datetime as _dt

        today_str = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y-%m-%d")
        base_meta = {
            "topic": spec["topic"],
            "difficulty": spec["difficulty"],
            "difficulty_label": spec["difficulty_label"],
            "source_label": prefetched["source_label"],
            "created_at": today_str,
        }
        video_meta_fields = {
            "poster_url": prefetched["poster_url"],
            "video_url": prefetched["video_url"],
            "hasPartAVideo": bool(prefetched["video_url"]),
        }
        final_items.append({
            "id": sid,
            "title": spec["title"],
            "kind": "full",
            "section": "all",
            "filename": full_fn,
            **base_meta,
            **video_meta_fields,
        })
        for sec, label in (("part_a", "Part A"), ("part_b", "Part B"), ("part_c", "Part C")):
            extra = video_meta_fields if sec == "part_a" else {"poster_url": "", "video_url": "", "hasPartAVideo": False}
            final_items.append({
                "id": f"{sid}-{sec}",
                "title": f"{spec['topic']} · {label}",
                "kind": sec,
                "section": sec,
                "filename": f"{sid}-{sec}.zip",
                **base_meta,
                **extra,
            })

    out_manifest = {"version": 1, "items": final_items}
    bank.save_manifest(out_manifest)
    print(f"[seed_online_bank] done: {len(final_items)} total bank entries in {out_dir}", flush=True)
    return out_manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed persistent VPS online question bank")
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "server" / "data" / "online_bank"),
        help="Target online bank directory",
    )
    parser.add_argument("--force", action="store_true", help="Rebuild all seeded ZIPs")
    args = parser.parse_args()
    out_dir = Path(args.out_dir).resolve()
    asyncio.run(seed_bank(out_dir, force=args.force))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
