#!/usr/bin/env python3
"""Seed the persistent VPS online question bank (`server/data/online_bank/`).

Creates 4 real, non-builtin-48 Guangdong-CELST-standard full `.zip` exams AND
12 real section-only `.zip` packages (4 `part_a`, 4 `part_b`, 4 `part_c`), using:
  - Latest unified `.zip` manifest format (`docs/PAPER_PACK_SPEC.md`)
  - Real Edge-TTS Neural English audio via `tools/tts_packager.py` & `server/part_a_video.py`
  - Distinct 1-to-1 bound online HD landscape video playlists (with Wikimedia Tier 3 fallback)
  - Full `validate_pack.validate(...)` and `ai_paper_generator.check(...)` verification

Idempotent: skips any item whose valid, up-to-date `.zip` already exists and is
referenced in `manifest.json`. Run on VPS with `server/.venv/bin/python tools/seed_online_bank.py`.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import os
import re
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

from server import (  # noqa: E402
    exercise_catalog,
    lightweight_tts,
    online_bank,
    part_a_video,
    r2_storage,
    secret_vault,
    video_resolver,
)
import validate_pack  # noqa: E402

try:
    secret_vault.load_runtime_env()
except Exception as exc:  # pragma: no cover - graceful local fallback
    print(f"[seed_online_bank] load_runtime_env skipped: {exc}", flush=True)


DEFAULT_FLOW: dict[str, int] = {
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
    "partCRecordSec": 120,
}

_WORD_RE = re.compile(r"[A-Za-z]+(?:['-][A-Za-z]+)*")


def _count_english_words(text: str) -> int:
    return len(_WORD_RE.findall(text or ""))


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
            "highlightSentence": (
                "On the sunny rooftop of our school, students built a small solar-powered greenhouse last spring."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是李华。\n"
                "任务：(1) 与来访的交换生 Mary 谈论校园太阳能温室社团的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "solar panel（太阳能电池板）",
                "moisture sensor（湿度传感器）",
                "canteen（食堂）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Hi Mary! Welcome to our school rooftop greenhouse. We started this project to grow fresh vegetables using clean solar energy."},
                {"speaker": "F", "text": "That sounds amazing! When did your club finish building it?"},
                {"speaker": "M", "text": "We designed it in February and finished building it last April. Our physics teacher helped us install the solar panels on the south wall."},
                {"speaker": "F", "text": "Do you have to water the plants by hand every day?"},
                {"speaker": "M", "text": "Not every day. Soil sensors check the moisture every ten minutes, and a small pump runs in the morning."},
                {"speaker": "M", "text": "We only visit on Friday afternoons to inspect the leaves and share ripe vegetables with the school canteen."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们在温室里主要种什么蔬菜？",
                    "keyPoints": ["vegetables", "mainly grow", "greenhouse"],
                    "references": [
                        "What vegetables do you mainly grow in the greenhouse?",
                        "Which kinds of vegetables are grown in the greenhouse?",
                    ],
                    "computerReplyTranscript": "We mainly grow tomatoes, lettuce, and some fresh herbs.",
                },
                {
                    "promptZh": "这个温室项目每个月需要多少电费？",
                    "keyPoints": ["how much", "electricity", "cost", "each month"],
                    "references": [
                        "How much electricity does the greenhouse cost each month?",
                        "How much do you pay for electricity every month?",
                    ],
                    "computerReplyTranscript": "Almost nothing, because the rooftop solar panels supply all the power.",
                },
                {
                    "promptZh": "新生怎样才能加入温室社团？",
                    "keyPoints": ["how", "new students", "join", "club"],
                    "references": [
                        "How can new students join the greenhouse club?",
                        "What should new students do to become club members?",
                    ],
                    "computerReplyTranscript": "They can sign up at the science lab every Tuesday after school.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When did the club finish building the greenhouse?",
                    "keyPoints": ["last April"],
                    "references": ["Last April.", "The club finished building it last April."],
                },
                {
                    "questionEn": "Who helped install the solar panels?",
                    "keyPoints": ["physics teacher"],
                    "references": ["Their physics teacher.", "Their physics teacher helped install them."],
                },
                {
                    "questionEn": "How often do the soil sensors check moisture?",
                    "keyPoints": ["every ten minutes"],
                    "references": ["Every ten minutes.", "They check moisture every ten minutes."],
                },
                {
                    "questionEn": "When do club members visit the rooftop to inspect the leaves?",
                    "keyPoints": ["Friday afternoons"],
                    "references": ["On Friday afternoons.", "They visit every Friday afternoon."],
                },
                {
                    "questionEn": "Where does the club share the harvested vegetables?",
                    "keyPoints": ["school canteen"],
                    "references": ["With the school canteen.", "They share them with the school canteen."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：林涛把旧花盆改成太阳能育苗箱，暴雨夜及时抢救电路后在科技节获奖。",
            "keywords": [
                {"en": "balcony", "zh": "阳台"},
                {"en": "solar panel", "zh": "太阳能板"},
                {"en": "rainstorm", "zh": "暴雨"},
                {"en": "waterproof tape", "zh": "防水胶带"},
                {"en": "first prize", "zh": "一等奖"},
            ],
            "storyTranscript": (
                "Last autumn, Lin Tao noticed several unused plastic pots sitting quietly behind his family's small balcony. "
                "Inspired by a lively biology lesson on green energy, he decided to build a tiny solar seedling box for the school science fair. "
                "He ordered a lightweight solar panel online and carefully connected it to a quiet cooling fan and a soft warm LED strip. "
                "Every morning before school, he checked the damp soil and recorded how fast the young sprouts lifted toward the light. "
                "During the first week, the seedlings grew stronger and greener than he had ever expected. "
                "However, on a windy Friday evening, a sudden rainstorm swept across the entire city. "
                "Lin Tao hurried home from the public library and was shocked to see rainwater dripping right beside the battery box. "
                "Instead of giving up in panic, he carried the wooden tray indoors, dried every wet wire patiently with a hairdryer, and sealed the loose corners tightly with waterproof tape. "
                "He tested the fan again and felt relieved when it began spinning smoothly. "
                "Two weeks later, his healthy seedlings stood tall beside neat charts. "
                "At the science fair, judges warmly praised his creative recycling plan and calm problem-solving, awarding him first prize."
            ),
            "keyPoints": [
                "Lin Tao used unused plastic pots on his balcony to build a solar seedling box.",
                "He connected a solar panel to a quiet cooling fan and a warm LED strip.",
                "He checked the soil daily and watched the seedlings grow fast in the first week.",
                "A sudden Friday rainstorm caused water to drip near the battery box.",
                "He moved the tray indoors, dried the wires with a hairdryer, and sealed the corners with waterproof tape.",
                "Judges praised his recycling idea and problem-solving and gave him first prize.",
            ],
            "sampleAnswer": (
                "Last autumn, Lin Tao turned several old plastic pots from his balcony into a small solar seedling box for his school science fair. "
                "He connected a solar panel to a quiet fan and an LED strip, and checked the plants every morning. "
                "The seedlings grew quickly during the first week. "
                "One Friday evening, however, a sudden rainstorm hit the city, and rainwater began dripping near the battery box. "
                "Lin Tao rushed home from the library, moved the box inside, dried every wire with a hairdryer, and sealed the corners with waterproof tape. "
                "Two weeks later, his seedlings looked healthy and strong. "
                "Impressed by his creativity and calm problem-solving, the science fair judges awarded him first prize."
            ),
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
            "highlightSentence": (
                "Last winter, local engineers joined hands with high school volunteers to restore a two-kilometer section carefully."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是社区生态志愿者陈晨。\n"
                "任务：(1) 与记者 Emma 谈论红树林步道修复工程的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "mangrove（红树林）",
                "mudflat（泥滩）",
                "driftwood（浮木）",
            ],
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
                    "keyPoints": ["recycled wooden boards", "resist", "strong typhoons"],
                    "references": [
                        "Can these recycled wooden boards resist strong typhoons?",
                        "Are the recycled boards strong enough to stand typhoons?",
                    ],
                    "computerReplyTranscript": "Yes, they are bolted tightly to raised concrete pillars designed for high tides.",
                },
                {
                    "promptZh": "游客在步道上应该遵守哪些规定？",
                    "keyPoints": ["rules", "visitors", "follow", "boardwalk"],
                    "references": [
                        "What rules should visitors follow on the boardwalk?",
                        "What should tourists pay attention to on the wooden path?",
                    ],
                    "computerReplyTranscript": "Please stay on the wooden path and never drop litter into the wetland.",
                },
                {
                    "promptZh": "今年秋季还会举办观鸟活动吗？",
                    "keyPoints": ["bird-watching", "activities", "this autumn"],
                    "references": [
                        "Will there be any bird-watching activities this autumn?",
                        "Are you planning to hold bird-watching events this autumn?",
                    ],
                    "computerReplyTranscript": "Yes, free guided tours start every Sunday morning in October.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When did the mangrove boardwalk reopen to the public?",
                    "keyPoints": ["last Saturday"],
                    "references": ["Last Saturday.", "It reopened last Saturday."],
                },
                {
                    "questionEn": "Why did the team avoid heavy construction trucks?",
                    "keyPoints": ["protect mudflats", "crabs", "baby fish"],
                    "references": [
                        "To protect the mudflats, crabs, and baby fish.",
                        "Because heavy trucks would crush the mudflats and disturb small crabs and baby fish.",
                    ],
                },
                {
                    "questionEn": "How long did the restoration project take?",
                    "keyPoints": ["four months"],
                    "references": ["Roughly four months.", "It took about four months."],
                },
                {
                    "questionEn": "How many student volunteers participated?",
                    "keyPoints": ["more than sixty"],
                    "references": ["More than sixty.", "Over sixty student volunteers participated."],
                },
                {
                    "questionEn": "What did volunteers collect every weekend?",
                    "keyPoints": ["driftwood"],
                    "references": ["Driftwood.", "They collected driftwood every weekend."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：周宁台风后号召邻里与退休渔民清理红树林废网，一月后拍到回归的珍稀白鹭。",
            "keywords": [
                {"en": "sunrise", "zh": "日出"},
                {"en": "fishing nets", "zh": "渔网"},
                {"en": "retired fishermen", "zh": "退休渔民"},
                {"en": "low tide", "zh": "退潮"},
                {"en": "white herons", "zh": "白鹭"},
            ],
            "storyTranscript": (
                "Zhou Ning loved taking sunrise photos near the quiet mangrove bay just outside her coastal hometown. "
                "The bright morning after a fierce summer typhoon, she walked down to the water expecting calm waves and soft golden light. "
                "Instead, she stopped in shock when she noticed torn fishing nets tangled tightly around dozens of young mangrove trees. "
                "Plastic bottles and broken ropes also floated beside the roots, blocking fresh seawater from moving freely. "
                "Without hesitation, she took clear pictures, posted them in a local community chat group, and warmly invited neighbors to join a weekend cleanup. "
                "Early the next Sunday, twenty residents arrived wearing rubber boots and thick gloves, including two kind retired fishermen who brought sharp cutting tools. "
                "Working steadily together at low tide, the team untied every trapped branch and filled fifteen large sacks with coastal waste. "
                "One month later, Zhou Ning returned with her camera at dawn to check the shoreline. "
                "The green leaves looked fresh and lively again. "
                "To her great delight, a graceful flock of rare white herons had settled quietly among the branches, rewarding her effort with the most meaningful sunrise photo she had ever captured."
            ),
            "keyPoints": [
                "Zhou Ning liked taking sunrise photos near the mangrove bay.",
                "After a fierce typhoon, she found torn fishing nets and plastic waste trapped on young trees.",
                "She posted clear photos in a community group and invited neighbors to clean up.",
                "Twenty residents, including two retired fishermen with tools, arrived on Sunday.",
                "At low tide, they freed trapped branches and filled fifteen sacks with waste.",
                "A month later, rare white herons returned and she took a meaningful photo.",
            ],
            "sampleAnswer": (
                "Zhou Ning often photographed sunrises near the mangrove bay outside her hometown. "
                "After a strong typhoon, she was shocked to find torn fishing nets and trash tangled around young mangrove trees. "
                "She immediately posted photos in a neighborhood chat group to organize a cleanup. "
                "The following Sunday morning, twenty residents turned up in boots and gloves, along with two retired fishermen carrying cutting tools. "
                "At low tide, they freed every trapped branch and collected fifteen sacks of waste. "
                "When Zhou Ning returned a month later at dawn, the trees had recovered and rare white herons were resting in the branches, giving her the most meaningful photo of her life."
            ),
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
            "highlightSentence": (
                "Although no deposit or barcode scanner exists, almost ninety-five percent of borrowed books steadily find their way back."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是夜间图书角发起人周明。\n"
                "任务：(1) 接受电台主持人 Grace 的电话采访，谈论深夜社区图书漂流的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "book exchange（图书漂流角）",
                "registration system（登记系统）",
                "delivery rider（外卖骑手）",
            ],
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
                    "keyPoints": ["types", "used books", "residents", "donate"],
                    "references": [
                        "What types of used books can residents donate?",
                        "What kinds of old books are accepted from local residents?",
                    ],
                    "computerReplyTranscript": "Novels, history books, and clean children's stories are always welcome, while outdated textbooks are politely declined.",
                },
                {
                    "promptZh": "遇到雨雪天气，图书角怎么防潮？",
                    "keyPoints": ["protect", "books", "damp weather", "rain"],
                    "references": [
                        "How do you protect the books from damp weather?",
                        "What measures do you take to keep the books dry on rainy days?",
                    ],
                    "computerReplyTranscript": "We sealed the door edges with rubber strips and check the shelves every Wednesday.",
                },
                {
                    "promptZh": "你们打算把这种模式推广到其他地铁站吗？",
                    "keyPoints": ["plan", "expand", "other subway stations"],
                    "references": [
                        "Do you plan to expand this model to other subway stations?",
                        "Will you build similar book booths at more subway stations?",
                    ],
                    "computerReplyTranscript": "Yes, two neighboring districts have already asked to build similar booths next spring.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How long ago did the 24-hour book exchange open?",
                    "keyPoints": ["eight months ago"],
                    "references": ["About eight months ago.", "It opened about eight months ago."],
                },
                {
                    "questionEn": "How many books went missing during the opening week?",
                    "keyPoints": ["twelve books"],
                    "references": ["Twelve books.", "Twelve books vanished during the opening week."],
                },
                {
                    "questionEn": "What percentage of books returned within three weeks?",
                    "keyPoints": ["over ninety percent"],
                    "references": ["Over ninety percent.", "More than ninety percent returned."],
                },
                {
                    "questionEn": "Who mostly visits the booth after midnight?",
                    "keyPoints": ["hospital nurses", "delivery riders", "university students"],
                    "references": [
                        "Hospital nurses, delivery riders, and university students.",
                        "Mostly nurses, delivery riders, and students.",
                    ],
                },
                {
                    "questionEn": "What note did they add to encourage borrowers to return books?",
                    "keyPoints": ["chalk note", "neighbor's gift"],
                    "references": [
                        "A chalk note asking them to treat each copy like a neighbor's gift.",
                        "They asked borrowers to treat every book like a gift from a neighbor.",
                    ],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：林溪深夜在社区图书亭发现匿名鼓励便签，互写两月后才知对方竟是夜班保安爷爷。",
            "keywords": [
                {"en": "book booth", "zh": "图书亭"},
                {"en": "sticky note", "zh": "便签纸"},
                {"en": "persistence", "zh": "坚持"},
                {"en": "jasmine tea", "zh": "茉莉花茶"},
                {"en": "security guard", "zh": "保安"},
            ],
            "storyTranscript": (
                "While preparing for her tough graduate entrance exam, Lin Xi walked home from the city library after eleven every chilly night. "
                "Her favorite tiny habit was pausing beneath the glowing community book booth beside the subway exit. "
                "One foggy Tuesday, she borrowed a worn collection of essays and discovered a pale yellow sticky note tucked inside chapter three. "
                "Written neatly in pencil, the short message read: Take a slow breath, because quiet persistence always pays off. "
                "Feeling deeply warmed after a discouraging mock test, Lin Xi wrote a cheerful thank-you reply inside the book when returning it the next week. "
                "Over the following two months, the strangers exchanged gentle notes about exam stress, ginger soup, and frosty mornings without ever crossing paths. "
                "Sometimes the mysterious friend even drew tiny smiling stars beside encouraging words. "
                "On the evening after her final exam, Lin Xi placed a small tin of jasmine tea and a handwritten farewell card on the wooden shelf. "
                "As she turned to leave, an elderly night-shift security guard stepped out from the shadows holding a familiar wooden pencil. "
                "Smiling softly, he thanked her for brightening his quiet, lonely winters."
            ),
            "keyPoints": [
                "Lin Xi visited the community book booth late at night while preparing for her exam.",
                "She discovered an encouraging pencil note on a yellow sticky note inside a borrowed book.",
                "She replied inside the book, starting two months of anonymous encouraging notes.",
                "After her final exam, she left a tin of jasmine tea and a farewell card on the shelf.",
                "An elderly night-shift security guard holding a familiar pencil appeared and thanked her.",
            ],
            "sampleAnswer": (
                "Every night after leaving the library during her exam preparation, Lin Xi stopped at a glowing book booth near the subway exit. "
                "One Tuesday, she found a yellow sticky note inside a borrowed essay collection encouraging her to stay patient and persistent. "
                "Touched by the message, she left a thank-you reply the next week. "
                "For two months, she and the unknown writer exchanged warm notes about exam pressure and winter mornings without meeting. "
                "After finishing her final exam, Lin Xi left a tin of jasmine tea and a farewell card on the shelf. "
                "Just then, an elderly night-shift security guard appeared holding a familiar pencil and thanked her for warming his lonely winters."
            ),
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
            "highlightSentence": (
                "When the kiln finally cools, ash drifting naturally across each clay bowl produces unexpected jade and amber glazes that machines can never replicate."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是传统陶瓷研究员沈远。\n"
                "任务：(1) 与国际纪录片导演 Sophia 探讨龙窑数字化保护的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "dragon kiln（龙窑）",
                "ash glaze（柴烧灰釉）",
                "chamber（窑室）",
            ],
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
                    "keyPoints": ["how many years", "apprentices", "manage fire", "independently"],
                    "references": [
                        "How many years do apprentices usually need before managing the fire independently?",
                        "How long does it take an apprentice to control the kiln fire alone?",
                    ],
                    "computerReplyTranscript": "At least five to six years, because seasonal humidity changes the kiln's behavior dramatically.",
                },
                {
                    "promptZh": "纪录片团队能否在下次开窑前进入现场拍摄？",
                    "keyPoints": ["documentary crew", "film inside", "before kiln opens"],
                    "references": [
                        "Can the documentary crew film inside before the kiln opens next time?",
                        "Are we allowed to film inside before the next opening of the kiln?",
                    ],
                    "computerReplyTranscript": "Yes, as long as everyone stays behind the safety line when temperatures exceed sixty degrees.",
                },
                {
                    "promptZh": "你们如何确保柴烧产生的烟雾符合现代环保标准？",
                    "keyPoints": ["wood smoke", "environmental standards"],
                    "references": [
                        "How do you ensure the wood smoke meets modern environmental standards?",
                        "What do you do to keep the smoke within environmental limits?",
                    ],
                    "computerReplyTranscript": "We installed multi-stage smoke scrubbers at the chimney base and only burn certified deadwood pine.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How much pine wood is needed for a single firing?",
                    "keyPoints": ["nearly four tons"],
                    "references": ["Nearly four tons.", "It requires almost four tons of pine wood."],
                },
                {
                    "questionEn": "How many chambers do the digital sensors monitor?",
                    "keyPoints": ["six chambers"],
                    "references": ["Six different chambers.", "They monitor six chambers."],
                },
                {
                    "questionEn": "Why did the sensors NOT replace the masters' judgment?",
                    "keyPoints": ["record temperature curves", "apprentices review"],
                    "references": [
                        "They only record temperature curves for apprentices to review afterward.",
                        "Because they are only used to record data for apprentices to study later.",
                    ],
                },
                {
                    "questionEn": "What percentage of bowls were lost in the last firing?",
                    "keyPoints": ["nearly twenty percent"],
                    "references": ["Nearly twenty percent.", "Almost twenty percent of the bowls were lost."],
                },
                {
                    "questionEn": "What caused the drop in draft in the upper chamber?",
                    "keyPoints": ["unexpected humidity"],
                    "references": ["Unexpected humidity.", "Unexpected humidity lowered the draft."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：林澈用电脑曲线复制祖父的柴烧茶盏却屡败，停电夜烧后悟出手艺与温度记录的关系。",
            "keywords": [
                {"en": "dragon kiln", "zh": "龙窑"},
                {"en": "temperature charts", "zh": "温度曲线"},
                {"en": "sleet storm", "zh": "冻雨"},
                {"en": "pine splints", "zh": "松木柴"},
                {"en": "amber", "zh": "琥珀色"},
            ],
            "storyTranscript": (
                "After graduating from a prestigious design academy in Shanghai, Lin Che returned to his misty mountain village hoping to modernize his grandfather's fragile dragon kiln. "
                "Convinced that precise math could finally eliminate wasted bowls, he spent six exhausting months drafting strict hourly temperature charts and installing electronic alarms across every chamber. "
                "Yet every experimental firing turned out strangely lifeless: the glazes looked smooth and identical, lacking the luminous depth that collectors deeply cherished. "
                "Frustrated and puzzled, Lin Che swallowed his pride and invited his elderly grandfather to supervise one final winter firing. "
                "Halfway through the second freezing night, a sudden sleet storm knocked out the village power grid, silencing every digital monitor and warning bell in an instant. "
                "Rather than halting the firing and losing hundreds of clay cups, the old master calmly handed Lin Che a handful of dry pine splints, telling him to judge heat by the glow between bricks and the sharp scent of wood smoke. "
                "By dawn, relying strictly on ear and eye, they pulled the glowing embers just in time. "
                "Three days later, the cooled chambers revealed bowls shimmering with rare silver and deep amber hues. "
                "From that morning on, Lin Che treated his sensors as quiet diaries rather than strict commands."
            ),
            "keyPoints": [
                "Lin Che returned from Shanghai to modernize his grandfather's dragon kiln with strict temperature charts.",
                "His computer-controlled firings looked smooth but lifeless, lacking deep natural glazes.",
                "He asked his grandfather to supervise one last winter firing.",
                "A winter sleet storm knocked out electricity and silenced all digital monitors.",
                "His grandfather taught him to judge heat by brick glow, sound, and smoke scent using pine splints.",
                "The cooled kiln yielded rich silver and amber bowls, teaching him to treat sensors as diaries rather than commands.",
            ],
            "sampleAnswer": (
                "After graduating in Shanghai, Lin Che returned home hoping to upgrade his grandfather's traditional dragon kiln with hourly temperature charts and electronic alarms. "
                "However, his precisely controlled bowls looked dull and lacked natural depth. "
                "He finally invited his grandfather to guide one last winter firing. "
                "During the second night, a sudden sleet storm cut off village electricity and shut down every monitor. "
                "Instead of stopping, his grandfather gave him dry pine splints and taught him to sense the heat through flame color, sound, and smoke smell. "
                "Three days later, they opened the kiln to discover bowls gleaming with rare silver and amber glazes. "
                "Since then, Lin Che has used sensors as quiet records rather than strict orders."
            ),
        },
    },
]


def _build_dialogue_transcript(dialogue_lines: list[dict[str, str]]) -> str:
    rows = []
    for turn in dialogue_lines:
        spk = "W" if turn.get("speaker") == "F" else "M"
        txt = str(turn.get("text") or "").strip()
        if txt:
            rows.append(f"{spk}: {txt}")
    return "\n".join(rows)


def _derive_keywords(transcript: str, topic: str) -> list[dict[str, str]]:
    words = re.findall(r"[A-Za-z][A-Za-z'-]{3,}", transcript or "")
    stop = {
        "that", "this", "with", "from", "have", "were", "been", "they", "their",
        "when", "where", "which", "while", "about", "after", "before", "into",
        "over", "under", "more", "than", "then", "also", "just", "only", "very",
        "could", "would", "should", "through", "again", "every", "some", "many",
    }
    picked: list[dict[str, str]] = []
    seen: set[str] = set()
    for w in words:
        wl = w.lower()
        if wl in stop or wl in seen:
            continue
        seen.add(wl)
        picked.append({"en": w, "zh": ""})
        if len(picked) >= 5:
            break
    return picked or [{"en": topic or "story", "zh": ""}]


def _build_dialogue_lines(spec: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"speaker": turn["speaker"], "text": turn["text"]}
        for turn in spec["partB"]["dialogue"]
    ]


def _make_manifest(spec: dict[str, Any], *, section: str = "full") -> dict[str, Any]:
    pid = spec["id"] if section == "full" else f"{spec['id']}-{section}"
    section_title = {
        "full": spec["title"],
        "part_a": f"{spec['title']} · PART A",
        "part_b": f"{spec['title']} · PART B",
        "part_c": f"{spec['title']} · PART C",
    }.get(section, spec["title"])
    m: dict[str, Any] = {
        "id": pid,
        "section": section,
        "title": section_title,
        "description": f"按 OpenCELST 统一标准封装的模拟卷（{spec['difficulty_label']} · {spec['topic']}）",
        "difficulty": spec["difficulty"],
        "topic": spec["topic"],
        "flow": dict(DEFAULT_FLOW),
    }
    if section in ("full", "part_a"):
        pa = spec["partA"]
        text = pa["text"]
        highlight = str(pa.get("highlightSentence") or "").strip()
        if not highlight:
            sents = part_a_video.split_sentences(text)
            highlight = sents[0] if sents else text
        m["partA"] = {
            "title": "Part A Reading Aloud（模仿朗读）",
            "fullScore": 20,
            "modelAudio": "media/partA/audio.mp3",
            "burnedInSubtitles": False,
            "subtitles": [],
            "text": text,
            "highlightSentence": highlight,
            "speakerHint": part_a_video.resolve_part_a_voice(),
            "prepareSec": 60,
            "recordSec": 60,
            "durationSec": 60,
        }
    if section in ("full", "part_b"):
        pb = spec["partB"]
        dialogue_lines = _build_dialogue_lines(spec)
        three_qs = []
        for i, q in enumerate(pb["threeQuestions"], 1):
            refs = list(q.get("references") or [])
            three_qs.append({
                "promptZh": q["promptZh"],
                "prepareSec": 20,
                "recordSec": 10,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
                "references": refs,
                "computerReplyAudio": f"media/partB/reply{i}.mp3",
                "computerReplyTranscript": q["computerReplyTranscript"],
                "replyPlayCount": 2,
                "replyGapMs": 2700,
            })
        five_as = []
        for i, q in enumerate(pb["fiveAnswers"], 1):
            refs = list(q.get("references") or [])
            five_as.append({
                "questionAudio": f"media/partB/question{i}.mp3",
                "questionEn": q["questionEn"],
                "prepareSec": 10,
                "recordSec": 10,
                "keyPoints": list(q.get("keyPoints") or refs[:3]),
                "references": refs,
                "questionPlayCount": 1,
                "includesLeadIn": False,
            })
        m["partB"] = {
            "title": "Part B Role Play（角色扮演）",
            "fullScore": 16,
            "scenarioZh": pb["scenarioZh"],
            "vocabLabel": str(pb.get("vocabLabel") or "参考词汇"),
            "vocabHints": list(pb.get("vocabHints") or []),
            "dialogueAudio": "media/partB/dialogue.mp3",
            "dialoguePlayCount": 1,
            "dialogueTranscript": _build_dialogue_transcript(dialogue_lines),
            "threeQuestions": three_qs,
            "fiveAnswers": five_as,
        }
    if section in ("full", "part_c"):
        pc = spec["partC"]
        key_pts = list(pc.get("keyPoints") or [])
        raw_kws = pc.get("keywords")
        if isinstance(raw_kws, list) and raw_kws and all(isinstance(k, dict) for k in raw_kws):
            keywords = [
                {"en": str(k.get("en") or "").strip(), "zh": str(k.get("zh") or "").strip()}
                for k in raw_kws
            ]
        else:
            keywords = _derive_keywords(pc["storyTranscript"], spec["topic"])
        m["partC"] = {
            "title": "Part C Retelling（故事复述）",
            "fullScore": 24,
            "storyHintZh": str(pc["storyHintZh"]).strip(),
            "keywords": keywords,
            "storyAudio": "media/partC/story.mp3",
            "storyTranscript": pc["storyTranscript"],
            "playCount": 2,
            "synopsisReadSec": 15,
            "interPlayGapSec": 5,
            "prepareSec": 60,
            "retellCountdownSec": 5,
            "recordSec": 120,
            "keyPoints": key_pts,
            "sampleAnswer": str(pc.get("sampleAnswer") or "").strip(),
        }
    return m


def _normalize_picked_clip(clip: dict[str, Any]) -> dict[str, Any]:
    url = str(clip.get("url") or clip.get("stream_url") or "").strip()
    embed_url = str(clip.get("embedUrl") or clip.get("embed_url") or "").strip()
    raw_kind = str(clip.get("kind") or "video").strip().lower()
    kind = "vimeo_embed" if raw_kind == "vimeo_embed" else "video"
    poster = str(clip.get("posterUrl") or clip.get("poster_url") or clip.get("thumbnail") or "").strip()
    fallback = str(clip.get("fallbackUrl") or clip.get("fallback_url") or "").strip()
    provider = str(clip.get("provider") or clip.get("source") or "pexels").strip().lower()
    asset_id = str(clip.get("assetId") or clip.get("asset_id") or "").strip()
    title = str(clip.get("title") or "").strip()
    duration_sec = float(clip.get("durationSec") or clip.get("duration_sec") or 0.0)
    width = int(clip.get("width") or 0)
    height = int(clip.get("height") or 0)
    out = {
        **clip,
        "kind": kind,
        "url": url,
        "poster_url": poster,
        "fallback_url": fallback,
        "source": provider,
        "provider": provider,
        "asset_id": asset_id,
        "title": title,
        "duration_sec": duration_sec,
        "width": width,
        "height": height,
    }
    if embed_url:
        out["embed_url"] = embed_url
    return out


def _is_preferred_hd_landscape(clip: dict[str, Any]) -> bool:
    w = int(clip.get("width") or 0)
    h = int(clip.get("height") or 0)
    if w <= 0 or h <= 0:
        return True
    return w >= 1280 and h >= 720 and w > h


_FALLBACK_WIKI_KEYWORDS = ("garden", "forest", "books", "ocean", "mountain", "river")


async def _pick_unique_video(
    query: str,
    used_urls: set[str],
    *,
    target_sec: float = 60.0,
    preferred_provider: str | None = None,
) -> dict[str, Any]:
    picked: list[dict[str, Any]] = []
    acc_dur = 0.0
    max_clips = part_a_video.PARTA_MAX_PLAYLIST_CLIPS
    primary_source = ""

    def _has_complete_single_clip() -> bool:
        return bool(picked and float(picked[0].get("duration_sec") or 0.0) >= 45.0)

    def _consume_candidates(raw_clips: list[dict[str, Any]], source_hint: str = "") -> None:
        nonlocal acc_dur, primary_source
        normalized = []
        for raw in raw_clips:
            if not isinstance(raw, dict):
                continue
            nc = _normalize_picked_clip(raw)
            if not nc["url"] or nc["url"] in used_urls:
                continue
            normalized.append(nc)
        # Prefer HD landscape, >=45s single clips, then longest duration across all active providers (incl. Coverr).
        normalized.sort(
            key=lambda c: (
                0 if _is_preferred_hd_landscape(c) else 1,
                0 if float(c.get("duration_sec") or 0.0) >= 45.0 else 1,
                -float(c.get("duration_sec") or 0.0),
            )
        )
        for nc in normalized:
            if _has_complete_single_clip() or len(picked) >= max_clips or acc_dur >= target_sec:
                break
            url = nc["url"]
            if url in used_urls:
                continue
            used_urls.add(url)
            picked.append(nc)
            acc_dur += max(0.0, float(nc.get("duration_sec") or 0.0))
            if not primary_source:
                primary_source = str(source_hint or nc.get("source") or "stock")

    # Pass 1: Resolve using preferred_provider when rotating across configured providers, else general stock.
    pref = str(preferred_provider or "").strip().lower()
    if pref:
        try:
            res = await video_resolver.resolve_stock_clips(
                query=query,
                count=8,
                min_duration=20.0,
                preferred_provider=pref,
            )
            raw_list = list((res or {}).get("clips") or [])
            _consume_candidates(raw_list, str((res or {}).get("source") or ""))
        except Exception as exc:
            print(f"[seed_online_bank] preferred video resolve warning ({pref}/{query}): {exc}", flush=True)

        if not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90 and len(picked) < max_clips):
            try:
                res = await video_resolver.resolve_stock_clips(query=query, count=8, min_duration=20.0)
                raw_list = list((res or {}).get("clips") or [])
                _consume_candidates(raw_list, str((res or {}).get("source") or ""))
            except Exception as exc:
                print(f"[seed_online_bank] video resolve fallback warning ({query}): {exc}", flush=True)
    else:
        try:
            res = await video_resolver.resolve_stock_clips(query=query, count=8, min_duration=20.0)
            raw_list = list((res or {}).get("clips") or [])
            _consume_candidates(raw_list, str((res or {}).get("source") or ""))
        except Exception as exc:
            print(f"[seed_online_bank] video resolve warning ({query}): {exc}", flush=True)

    # Pass 2: Keyless Wikimedia Tier 3 fallback when stock providers yielded insufficient coverage.
    if (not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90)) and len(picked) < max_clips:
        for wiki_q, min_d in ((query, 45.0), (query, 20.0)):
            if _has_complete_single_clip() or (acc_dur >= target_sec * 0.90 and picked) or len(picked) >= max_clips:
                break
            try:
                wiki_clips = await part_a_video._fetch_wikimedia_video_candidates(
                    wiki_q,
                    set(used_urls),
                    min_duration=min_d,
                )
                _consume_candidates(list(wiki_clips or []), "wikimedia")
            except Exception as exc:
                print(f"[seed_online_bank] wikimedia fallback warning ({wiki_q}): {exc}", flush=True)
        if not picked or (not _has_complete_single_clip() and acc_dur < target_sec * 0.90):
            for kw in _FALLBACK_WIKI_KEYWORDS:
                if _has_complete_single_clip() or (acc_dur >= target_sec * 0.90 and picked) or len(picked) >= max_clips:
                    break
                try:
                    wiki_clips = await part_a_video._fetch_wikimedia_video_candidates(
                        kw,
                        set(used_urls),
                        min_duration=45.0,
                    )
                    _consume_candidates(list(wiki_clips or []), "wikimedia")
                except Exception as exc:
                    print(f"[seed_online_bank] wikimedia broad fallback warning ({kw}): {exc}", flush=True)

    if not picked:
        return {
            "clips": [],
            "video_source": "gradient_fallback",
            "video_url": "",
            "poster_url": "",
            "source_label": "AI 模拟卷",
        }

    first = picked[0]
    providers_used = {str(c.get("source") or "").strip().lower() for c in picked if c.get("source")}
    video_source_name = next(iter(providers_used)) if len(providers_used) == 1 else "stock_playlist"
    first_provider = str(first.get("source") or primary_source or "stock").strip().lower()
    source_label = first_provider.capitalize() if first_provider else "AI 模拟卷"
    return {
        "clips": picked,
        "video_source": video_source_name,
        "video_url": str(first.get("url") or ""),
        "poster_url": str(first.get("poster_url") or ""),
        "source_label": source_label,
    }


def _is_pack_up_to_date(zip_path: Path, expected_section: str) -> bool:
    if not zip_path.is_file():
        return False
    if validate_pack.validate(str(zip_path)):
        return False
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
    except Exception:
        return False
    if not isinstance(manifest, dict):
        return False
    if "schemaVersion" in manifest:
        return False
    if not isinstance(manifest.get("flow"), dict) or len(manifest["flow"]) < len(DEFAULT_FLOW):
        return False
    sec = str(manifest.get("section") or "full").strip().lower()
    if sec != expected_section:
        return False
    if expected_section in ("full", "part_a"):
        pa = manifest.get("partA") or {}
        vs = pa.get("videoSource")
        if not isinstance(vs, dict):
            return False
        vs_clips = vs.get("clips")
        if not isinstance(vs_clips, list) or not vs_clips:
            return False
        video_clips = [
            c for c in vs_clips
            if isinstance(c, dict)
            and str(c.get("kind") or "video").strip().lower() == "video"
            and str(c.get("url") or "").strip().startswith(("http://", "https://"))
        ]
        if not video_clips:
            return False
    if expected_section in ("full", "part_b"):
        pb = manifest.get("partB") or {}
        if pb.get("dialoguePlayCount") != 1:
            return False
        if not str(pb.get("dialogueTranscript") or "").strip():
            return False
    if expected_section in ("full", "part_c"):
        pc = manifest.get("partC") or {}
        kws = pc.get("keywords")
        if not isinstance(kws, list) or len(kws) != 5:
            return False
        if not all(isinstance(k, dict) and str(k.get("en") or "").strip() and str(k.get("zh") or "").strip() for k in kws):
            return False
        wc = _count_english_words(str(pc.get("storyTranscript") or ""))
        if not (160 <= wc <= 240):
            return False
    return True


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
            mod_m["partA"].pop("videoAsset", None)
            mod_m["partA"].pop("videoUrl", None)
        elif section == "part_b":
            mod_m["partB"] = dict(full_m["partB"])
        elif section == "part_c":
            mod_m["partC"] = dict(full_m["partC"])
        out_zip.parent.mkdir(parents=True, exist_ok=True)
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
    configured_providers = part_a_video.configured_stock_providers()

    for idx, spec in enumerate(SEED_SPECS):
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
            and _is_pack_up_to_date(full_zip, "full")
            and all(_is_pack_up_to_date(p, sec) for sec, p in part_files.items())
            and sid in existing_by_id
            and all(f"{sid}-{sec}" in existing_by_id for sec in part_files)
        )
        if all_exist:
            print(f"[seed_online_bank] skip existing {sid}", flush=True)
            final_items.append(existing_by_id[sid])
            for sec in ("part_a", "part_b", "part_c"):
                final_items.append(existing_by_id[f"{sid}-{sec}"])
            continue

        print(f"[seed_online_bank] building {sid} ({spec['topic']}) ...", flush=True)
        pref = configured_providers[idx % len(configured_providers)] if configured_providers else None
        if pref:
            prefetched = await _pick_unique_video(
                spec["video_query"],
                used_video_urls,
                preferred_provider=pref,
            )
        else:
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
            dur_sec = int(round(float(pa_meta["duration_sec"])))
            manifest["partA"]["videoSource"] = pa_meta["video_source"]
            manifest["partA"]["subtitles"] = pa_meta["subtitles"]
            manifest["partA"]["recordSec"] = dur_sec
            manifest["partA"]["durationSec"] = dur_sec
            manifest["partA"].pop("videoAsset", None)
            manifest["partA"].pop("videoUrl", None)

            (work_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (work_dir / "dialogue_lines.json").write_text(
                json.dumps(_build_dialogue_lines(spec), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            staged_full = await _run_tts_pack(work_dir, staged_dir, spec["topic"])

            full_zip.parent.mkdir(parents=True, exist_ok=True)
            tmp_full = full_zip.with_suffix(".zip.tmp")
            srt_text = lightweight_tts.format_srt(pa_meta.get("subtitles") or [])
            with zipfile.ZipFile(staged_full, "r") as zin, zipfile.ZipFile(
                tmp_full, "w", compression=zipfile.ZIP_DEFLATED
            ) as zout:
                for info in zin.infolist():
                    if info.filename in (
                        "manifest.json",
                        "media/partA/audio.mp3",
                        "media/partA/subtitles.srt",
                    ):
                        continue
                    zout.writestr(info, zin.read(info.filename))
                zout.writestr(
                    "manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                )
                zout.write(pa_meta["audio_path"], arcname="media/partA/audio.mp3")
                if srt_text.strip():
                    zout.writestr("media/partA/subtitles.srt", srt_text.encode("utf-8"))
            os.replace(tmp_full, full_zip)

            errs = validate_pack.validate(str(full_zip))
            if errs:
                raise RuntimeError(f"validate_pack failed for {full_zip}: {errs}")

            for sec, ppath in part_files.items():
                _extract_part_zip(full_zip, sec, spec, ppath)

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
            extra = (
                video_meta_fields
                if sec == "part_a"
                else {"poster_url": "", "video_url": "", "hasPartAVideo": False}
            )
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


def sync_bank_to_catalog(
    out_dir: Path,
    catalog_dir: Path,
    *,
    force_r2_upload: bool = False,
    r2_client: Any = None,
) -> dict[str, Any]:
    """Register/upgrade all seeded bank items into `ExerciseCatalog` (and R2 if configured)."""
    bank = online_bank.OnlineBankManager(out_dir)
    catalog = exercise_catalog.ExerciseCatalog(catalog_dir)
    r2 = r2_client if r2_client is not None else r2_storage.get_r2_client()
    r2_ready = r2.is_configured()

    total = 0
    synced = 0
    r2_count = 0
    local_count = 0

    for kind in ("full", "part_a", "part_b", "part_c"):
        section = "all" if kind == "full" else kind
        items = bank.list_items(kind=kind, shuffle=False, limit=50)
        for it in items:
            pid = str(it.get("id") or "").strip()
            fn = str(it.get("filename") or "").strip()
            if not pid or not fn:
                continue
            zp = bank.zip_path_for(kind, fn)
            if zp is None or not zp.is_file():
                continue
            total += 1
            file_size = zp.stat().st_size
            existing = catalog.get_item_raw(pid)
            needs_register = (
                existing is None
                or force_r2_upload
                or (r2_ready and not str(existing.get("r2Key") or "").strip())
                or int(existing.get("sizeBytes") or 0) != file_size
            )
            if needs_register:
                entry = catalog.register_paper(
                    paper_id=pid,
                    title=str(it.get("title") or pid),
                    section=section,
                    source_label=str(it.get("sourceLabel") or "AI 模拟卷"),
                    topic=str(it.get("topic") or ""),
                    summary=str(it.get("summary") or ""),
                    created_at=str(it.get("createdAt") or ""),
                    poster_url=str(it.get("posterUrl") or ""),
                    video_url=str(it.get("videoUrl") or ""),
                    zip_path=zp,
                    r2_client=r2,
                )
                synced += 1
                storage_kind = entry.get("storage")
            else:
                storage_kind = "r2" if str(existing.get("r2Key") or "").strip() else "local"
            if storage_kind == "r2":
                r2_count += 1
            else:
                local_count += 1

    summary = {
        "total": total,
        "synced": synced,
        "r2_count": r2_count,
        "local_count": local_count,
        "r2_configured": r2_ready,
    }
    print(
        f"[seed_online_bank] catalog sync: total={total} synced={synced} "
        f"r2={r2_count} local={local_count} r2_configured={r2_ready}",
        flush=True,
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed persistent VPS online question bank")
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "server" / "data" / "online_bank"),
        help="Target online bank directory",
    )
    parser.add_argument("--force", action="store_true", help="Rebuild all seeded ZIPs")
    parser.add_argument(
        "--sync-catalog",
        action="store_true",
        help="Register/upgrade all seeded bank items into ExerciseCatalog (and R2 if configured).",
    )
    parser.add_argument(
        "--catalog-dir",
        default="",
        help="Target ExerciseCatalog data directory (defaults to out-dir parent).",
    )
    args = parser.parse_args()
    out_dir = Path(args.out_dir).resolve()
    asyncio.run(seed_bank(out_dir, force=args.force))
    if args.sync_catalog:
        catalog_dir = Path(args.catalog_dir).resolve() if args.catalog_dir else out_dir.parent
        sync_bank_to_catalog(out_dir, catalog_dir, force_r2_upload=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
