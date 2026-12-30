#!/usr/bin/env python3
"""Curated Guangdong-CELST-standard exam specs for the persistent online question bank.

Exports ``SEED_SPECS`` containing 20 complete, original, non-builtin-48 exam specifications
(``bank-001`` .. ``bank-020``), evenly balanced across all 4 difficulty tiers (5 each:
``basic``, ``standard``, ``advanced``, ``challenge``). Each spec builds into 1 full ``.zip``
exam plus 3 section-only ``.zip`` packages (``part_a``, ``part_b``, ``part_c``) = 80 packages.
"""
from __future__ import annotations

from typing import Any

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
    {
        "id": "bank-005",
        "title": "社区单车维修驿站",
        "topic": "社区单车维修驿站",
        "difficulty": "basic",
        "difficulty_label": "基础入门",
        "video_query": "bicycle repair workshop tools cycling",
        "partA": {
            "text": (
                "Every Saturday morning, a corner beside the neighborhood park turns into a cheerful bicycle repair station. "
                "Retired mechanics and high school helpers arrange wrenches, oil cans, and spare inner tubes along two wooden tables. "
                "Residents bring bicycles with flat tires, noisy chains, or loose brakes instead of leaving them rusting behind apartment stairs. "
                "Volunteers always show owners how to pump tires properly and tighten simple bolts by themselves. "
                "Last year alone, the small station saved more than three hundred old bikes from local waste sites. "
                "By sharing practical tools and friendly advice, the corner keeps short city trips clean and lively."
            ),
            "highlightSentence": (
                "Last year alone, the small station saved more than three hundred old bikes from local waste sites."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是社区单车维修驿站志愿者张伟。\n"
                "任务：(1) 与交换生 Ben 谈论社区免费修车驿站的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "inner tube（内胎）",
                "wrench（扳手）",
                "brake（刹车）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Hey Ben, welcome to our neighborhood bike station. We open every Saturday morning from eight to eleven."},
                {"speaker": "F", "text": "What a helpful idea! Do residents have to pay for labor when you fix a bike?"},
                {"speaker": "M", "text": "No, all repair advice and labor are free. Riders only pay cost price if they need a brand-new inner tube or chain."},
                {"speaker": "F", "text": "How many volunteers usually work together on weekends?"},
                {"speaker": "M", "text": "Usually eight people. Three retired mechanics guide five local students so everyone learns safe repair habits."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们最常遇到哪些自行车故障？",
                    "keyPoints": ["common", "bicycle problems", "fix"],
                    "references": [
                        "What bicycle problems do you fix most often?",
                        "Which common bike troubles do you see most frequently?",
                    ],
                    "computerReplyTranscript": "Mostly flat tires, rusty chains, and loose brakes caused by riding in the rain. We also adjust bicycle seats and check bells carefully for growing kids every single month.",
                },
                {
                    "promptZh": "如果下雨，驿站还会正常开放吗？",
                    "keyPoints": ["still open", "rains", "rainy day"],
                    "references": [
                        "Does the station still open when it rains?",
                        "What happens to the repair station on rainy Saturdays?",
                    ],
                    "computerReplyTranscript": "When heavy rain comes, we move our two tool tables inside the community hall beside the gate and hang a bright yellow sign outside so riders easily spot us.",
                },
                {
                    "promptZh": "居民可以捐赠闲置的旧自行车吗？",
                    "keyPoints": ["residents", "donate", "unused bicycles"],
                    "references": [
                        "Can residents donate their unused old bicycles?",
                        "Are old bicycles accepted as donations from neighbors?",
                    ],
                    "computerReplyTranscript": "Yes, we repaint and repair donated bikes during school holidays and give them free to migrant workers living near the bus station who commute to work early each morning.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When does the neighborhood bike station open every Saturday?",
                    "keyPoints": ["eight to eleven"],
                    "references": ["From eight to eleven in the morning.", "It opens from eight to eleven."],
                },
                {
                    "questionEn": "How many retired mechanics help guide the students?",
                    "keyPoints": ["three"],
                    "references": ["Three retired mechanics.", "Three."],
                },
                {
                    "questionEn": "What common bike problems are caused by riding in the rain?",
                    "keyPoints": ["flat tires", "rusty chains", "loose brakes"],
                    "references": ["Flat tires, rusty chains, and loose brakes.", "Mostly flat tires, rusty chains, and loose brakes."],
                },
                {
                    "questionEn": "Where do volunteers move the tables during heavy rain?",
                    "keyPoints": ["community hall"],
                    "references": ["Inside the community hall.", "To the community hall beside the gate."],
                },
                {
                    "questionEn": "Who receives the repaired donated bicycles?",
                    "keyPoints": ["migrant workers"],
                    "references": ["Migrant workers.", "Migrant workers living near the bus station."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：阿明骑旧车去面试途中链条断裂，邻里修车驿站的退休师傅免费抢修并帮他按时赶到。",
            "keywords": [
                {"en": "chain", "zh": "车链"},
                {"en": "interview", "zh": "面试"},
                {"en": "repair table", "zh": "维修台"},
                {"en": "oil can", "zh": "油壶"},
                {"en": "bus stop", "zh": "公交站"},
            ],
            "storyTranscript": (
                "One crisp October morning, Tom rode his brother's old blue bicycle toward a bookstore for his very first part-time job interview. "
                "He left home half an hour early because he wanted to arrive calm and neatly dressed. "
                "However, just two blocks past the corner bakery, a sharp metallic snap echoed beneath his pedals. "
                "The rusted chain had slipped off and tangled tightly around the rear wheel. "
                "Tom pulled over in panic, checking his watch as precious minutes slipped away while black grease stained his fingertips. "
                "No taxi appeared along the quiet side street, and walking would surely make him late. "
                "Suddenly, an elderly man sweeping outside a tiny neighborhood bike corner waved him over to a wooden repair table. "
                "Without asking for payment, the retired mechanic loosened the axle, snapped the chain cleanly back in place, and brushed on two drops from a brass oil can. "
                "He even handed Tom a fresh wet towel so his white shirt stayed spotless. "
                "Ten minutes later, Tom cycled smoothly into the bookstore doorway right on time. "
                "After winning the job, he returned every Saturday morning to hand tools and help other riders."
            ),
            "keyPoints": [
                "Tom rode an old blue bicycle early one morning to a bookstore job interview.",
                "His bicycle chain snapped and got stuck near the rear wheel.",
                "He panicked because no taxi came and grease stained his fingers.",
                "A retired mechanic waved him to a wooden neighborhood repair table.",
                "The mechanic fixed and oiled the chain for free and gave him a wet towel.",
                "Tom arrived at the interview on time and got the job.",
                "He began volunteering at the repair corner every Saturday morning.",
            ],
            "sampleAnswer": (
                "One October morning, Tom rode his brother's old blue bicycle to a bookstore for his first part-time job interview. "
                "Halfway past the bakery, the rusty chain snapped loudly and tangled tightly around the back wheel. "
                "With black grease staining his hands and no taxis passing by, Tom worried he would miss the interview. "
                "Luckily, a retired mechanic waving from a nearby bike station invited him over to his repair table. "
                "The kind man quickly reattached the chain, added two drops of oil, and gave Tom a clean wet towel to wipe his hands. "
                "Tom reached the bookstore right on time and successfully won the job. "
                "Grateful for the unexpected kindness, he returned every Saturday morning afterward to hand tools and help other neighborhood riders."
            ),
        },
    },
    {
        "id": "bank-006",
        "title": "高山茶园生态采摘",
        "topic": "高山茶园生态采摘",
        "difficulty": "standard",
        "difficulty_label": "标准实战",
        "video_query": "tea plantation hills morning mist",
        "partA": {
            "text": (
                "High above the river valley, curved rows of green tea bushes climb gently across misty mountain slopes. "
                "Each dawn in early April, pickers carry woven bamboo baskets along narrow stone steps before the sun grows bright. "
                "Rather than spraying harsh chemicals, local farmers plant wild flowers between the bushes to attract helpful insects. "
                "Fresh leaves are picked by hand using two fingers so only the softest buds enter the basket. "
                "Inside the wooden drying house, workers turn the leaves calmly over warm charcoal air to keep their natural sweetness. "
                "Every cup reflects clean soil, patient hands, and mountain clouds."
            ),
            "highlightSentence": (
                "Rather than spraying harsh chemicals, local farmers plant wild flowers between the bushes to attract helpful insects."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是高山茶园青年茶农林岚。\n"
                "任务：(1) 与美食博主 Chloe 谈论高山生态茶园采摘的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "tea bud（茶芽）",
                "bamboo basket（竹篓）",
                "charcoal（木炭）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "The morning mist looks breathtaking, Lin! When does your family begin the spring tea harvest?"},
                {"speaker": "M", "text": "Usually in the first week of April, right after two days of gentle rain. Fresh buds hold the sweetest aroma before noon."},
                {"speaker": "F", "text": "I noticed yellow flowers growing between the tea rows. Are those just for decoration?"},
                {"speaker": "M", "text": "Not at all! They shelter tiny ladybugs that eat leaf pests naturally, so we haven't sprayed chemical pesticides for six years."},
                {"speaker": "F", "text": "That explains why the leaves look so glossy and healthy."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "一名采茶工一天大概能采多少鲜叶？",
                    "keyPoints": ["how many", "fresh leaves", "picker", "one day"],
                    "references": [
                        "How many fresh leaves can one picker collect in a day?",
                        "How much fresh tea can a worker pick each day?",
                    ],
                    "computerReplyTranscript": "An experienced picker gathers about four kilograms of soft buds before sunset. Since four kilograms dry down to one kilogram of finished tea, every single gram demands great patience and care.",
                },
                {
                    "promptZh": "游客可以提前预约体验手工制茶吗？",
                    "keyPoints": ["visitors", "book ahead", "experience", "making tea"],
                    "references": [
                        "Can visitors book ahead to experience making tea by hand?",
                        "Are tourists allowed to try handmade tea processing with a booking?",
                    ],
                    "computerReplyTranscript": "Yes, we host small groups of twelve guests every weekend in May. Booking three days early helps us prepare enough clean bamboo trays, warm stoves, and cotton aprons.",
                },
                {
                    "promptZh": "你们怎样保护山坡水土不被雨水冲刷？",
                    "keyPoints": ["protect", "hillside soil", "rainwater"],
                    "references": [
                        "How do you protect the hillside soil from heavy rainwater?",
                        "What do farmers do to stop rain from washing away the mountain soil?",
                    ],
                    "computerReplyTranscript": "We build low stone edges along every terrace and leave cut grass beside the roots. Those soft natural layers absorb rainwater slowly instead of letting dark mud slide downhill.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When does the family normally start the spring tea harvest?",
                    "keyPoints": ["first week of April"],
                    "references": ["In the first week of April.", "Usually in the first week of April."],
                },
                {
                    "questionEn": "How many years has the farm avoided chemical pesticides?",
                    "keyPoints": ["six years"],
                    "references": ["Six years.", "They haven't sprayed chemical pesticides for six years."],
                },
                {
                    "questionEn": "How much finished tea comes from four kilograms of fresh buds?",
                    "keyPoints": ["one kilogram"],
                    "references": ["One kilogram.", "Four kilograms dry down to one kilogram."],
                },
                {
                    "questionEn": "How many guests can join each weekend workshop in May?",
                    "keyPoints": ["twelve"],
                    "references": ["Twelve guests.", "Small groups of twelve guests."],
                },
                {
                    "questionEn": "What do farmers leave beside the roots to absorb rainwater?",
                    "keyPoints": ["cut grass"],
                    "references": ["Cut grass.", "They leave cut grass beside the roots."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：玛丽上山跟外婆学采春茶时误采老叶，经指导重采嫩芽并悟出专注与尊重自然之道。",
            "keywords": [
                {"en": "mist", "zh": "薄雾"},
                {"en": "bamboo basket", "zh": "竹篓"},
                {"en": "coarse leaves", "zh": "粗老叶"},
                {"en": "wooden tray", "zh": "木托盘"},
                {"en": "aroma", "zh": "香气"},
            ],
            "storyTranscript": (
                "Last April, Mary traveled to her grandmother's hillside village to help with the annual spring tea harvest. "
                "Eager to prove herself fast and helpful, she strapped on a woven bamboo basket and raced straight into the rows through cool silver mist. "
                "While her grandmother moved slowly between the shrubs, Mary grabbed handfuls of leaves quickly so her basket filled within an hour. "
                "She felt proud carrying the heavy load back to the courtyard drying room. "
                "However, when her grandmother inspected the wooden tray, she sighed gently and held up several thick coarse leaves. "
                "Mary realized in embarrassment that rushing had crushed the tender buds and mixed in bitter stems that would spoil the whole pot. "
                "Instead of scolding her, the old farmer placed a small wooden stool beside the best row and showed Mary how to pinch only the top two leaves with her thumb and finger. "
                "The next morning, Mary slowed down, listened to the mountain stream, and worked carefully until noon. "
                "When her fresh buds cooled beside the warm stove that evening, a sweet honey-like aroma floated across the room, making her first handmade cup truly unforgettable."
            ),
            "keyPoints": [
                "Mary visited her grandmother's mountain village for the spring tea harvest.",
                "Eager to be fast, she rushed and filled her bamboo basket quickly.",
                "Her grandmother checked the wooden tray and found many thick coarse leaves and bitter stems.",
                "Mary felt embarrassed because rushing crushed the tender buds.",
                "Her grandmother patiently taught her to pinch only the top two soft leaves.",
                "The next morning, Mary worked calmly and carefully until noon.",
                "Her tea gave off a sweet honey-like aroma and tasted unforgettable.",
            ],
            "sampleAnswer": (
                "Last April, Mary traveled to her grandmother's hillside village to help pick fresh spring tea. "
                "Wanting to impress everyone with her speed, she hurried through the cool misty rows and filled her woven bamboo basket within an hour. "
                "Back at the courtyard drying room, however, her grandmother noticed many coarse leaves and crushed stems on the wooden tray, which would make the tea taste bitter. "
                "Feeling embarrassed, Mary sat beside her grandmother and watched patiently as she taught her to pinch only the soft top two leaves carefully. "
                "The following morning, Mary slowed down and picked thoughtfully until noon. "
                "That evening, as the leaves warmed beside the charcoal stove, a sweet honey-like aroma filled the room, giving Mary the best handmade cup of tea she had ever tasted."
            ),
        },
    },
    {
        "id": "bank-007",
        "title": "城市屋顶养蜂计划",
        "topic": "城市屋顶养蜂计划",
        "difficulty": "advanced",
        "difficulty_label": "进阶突破",
        "video_query": "beekeeping honey bees rooftop flowers",
        "partA": {
            "text": (
                "Far above crowded traffic streets, wooden beehives now rest quietly atop several sunny city office roofs. "
                "Urban beekeepers discovered that blooming balcony flowers, park trees, and street herbs supply rich nectar throughout three warm seasons. "
                "Small shaded water bowls sit beside each hive so busy honeybees never have to fly across hot concrete roads to drink. "
                "Every autumn, caretakers check the frames gently and harvest only surplus honey, leaving plenty behind for winter warmth. "
                "Rather than increasing danger, calm rooftop colonies help pollinate nearby gardens and teach city residents how closely nature shapes daily meals."
            ),
            "highlightSentence": (
                "Every autumn, caretakers check the frames gently and harvest only surplus honey, leaving plenty behind for winter warmth."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是城市屋顶养蜂项目负责人周锐。\n"
                "任务：(1) 接受电台记者 Hannah 的采访，谈论市中心屋顶养蜂计划的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "beehive（蜂箱）",
                "nectar（花蜜）",
                "pollinate（授粉）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "People often worry when they hear about beehives on an office building roof. Are the bees actually calm around humans?"},
                {"speaker": "M", "text": "Surprisingly calm! Honeybees stay focused on nearby flowers and trees, and we placed wooden screens around the roof rail so their flight path rises high above the walking deck."},
                {"speaker": "F", "text": "How did you convince the building manager to approve the project?"},
                {"speaker": "M", "text": "We invited him to observe a rooftop hive in another district for one afternoon. Once he saw how clean and quiet the four white boxes were, he gave us the east corner immediately."},
                {"speaker": "F", "text": "That sounds reassuring. Seeing them calm in person really changes people's minds."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "这些屋顶蜂箱一年能收获多少蜂蜜？",
                    "keyPoints": ["how much honey", "rooftop hives", "each year"],
                    "references": [
                        "How much honey do these rooftop hives produce each year?",
                        "How much honey can you harvest from the hives every year?",
                    ],
                    "computerReplyTranscript": "Each healthy hive yields around fifteen kilograms of golden honey every autumn. We always leave at least twenty kilograms inside the wooden box so the busy colony stays warm and strong through winter.",
                },
                {
                    "promptZh": "夏季气温很高时，你们怎么给蜂箱降温？",
                    "keyPoints": ["cool down", "beehives", "hot summer"],
                    "references": [
                        "How do you keep the beehives cool during hot summer days?",
                        "What do you do to protect the bees from high summer heat?",
                    ],
                    "computerReplyTranscript": "We installed breathable canvas awnings overhead and painted every wooden lid pale white to reflect harsh sunlight. Shallow bowls filled with smooth pebbles and cool water sit two meters away for drinking.",
                },
                {
                    "promptZh": "普通上班族怎样参与这项养蜂计划？",
                    "keyPoints": ["office workers", "take part", "project"],
                    "references": [
                        "How can ordinary office workers take part in the project?",
                        "What can employees do to support the rooftop beekeeping plan?",
                    ],
                    "computerReplyTranscript": "They can plant lavender or fresh mint on sunny office windowsills and join our monthly observation workshop held on the third Thursday during lunch break to learn safely from experienced keepers.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "Why did the team place wooden screens around the roof rail?",
                    "keyPoints": ["raise flight path", "above walking deck"],
                    "references": ["To make the bees fly high above the walking deck.", "So their flight path rises above the deck."],
                },
                {
                    "questionEn": "Which corner of the roof did the building manager offer?",
                    "keyPoints": ["east corner"],
                    "references": ["The east corner.", "He gave them the east corner."],
                },
                {
                    "questionEn": "How much honey do caretakers leave inside each hive for winter?",
                    "keyPoints": ["at least twenty kilograms"],
                    "references": ["At least twenty kilograms.", "Twenty kilograms."],
                },
                {
                    "questionEn": "What color are the wooden lids painted to reflect summer sunlight?",
                    "keyPoints": ["pale white"],
                    "references": ["Pale white.", "They are painted pale white."],
                },
                {
                    "questionEn": "When is the monthly observation workshop held?",
                    "keyPoints": ["third Thursday", "lunch break"],
                    "references": ["On the third Thursday during lunch break.", "Every third Thursday at lunch."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：邻居起初反对屋顶养蜂并投诉，直至盛夏果园大丰收与品尝新蜜后态度彻底转变。",
            "keywords": [
                {"en": "complaint", "zh": "投诉"},
                {"en": "rooftop hive", "zh": "屋顶蜂箱"},
                {"en": "balcony lemons", "zh": "阳台柠檬"},
                {"en": "amber jar", "zh": "琥珀蜜罐"},
                {"en": "lavender", "zh": "薰衣草"},
            ],
            "storyTranscript": (
                "When retired teacher Tom placed two wooden beehives atop his apartment building, his downstairs neighbor Mary filed a polite complaint the very next morning. "
                "She worried her balcony herbs would become crowded with frightening insects and kept her sliding glass door shut throughout spring. "
                "Instead of arguing, Tom calmly invited Mary to step onto the terrace at dusk while he explained how gentle honeybees rarely sting unless threatened. "
                "He even set up a tall bamboo fence so the bees flew cleanly upward past the roofline. "
                "Still cautious, Mary waited quietly indoors, watching her potted lemon tree near the railing each week. "
                "By early summer, something remarkable happened across her tiny garden: dozens of fragrant blossoms turned into plump green lemons, far more than in the previous five years combined. "
                "Curious at last, Mary accepted Tom's invitation to observe the autumn harvest wearing a borrowed mesh hat. "
                "When Tom handed her a warm amber jar filled with wildflower honey carrying the light scent of her own lemon leaves, Mary laughed brightly. "
                "The next weekend, she arrived upstairs carrying three pots of blooming lavender for the roof."
            ),
            "keyPoints": [
                "Tom placed two wooden beehives on the apartment roof.",
                "His downstairs neighbor Mary complained out of fear and shut her glass door.",
                "Tom stayed calm, explained gentle bee habits, and built a bamboo fence.",
                "In early summer, Mary's balcony lemon tree produced far more fruit than before.",
                "She realized the bees had pollinated her blossoms effectively.",
                "Mary wore a mesh hat to watch the autumn honey harvest.",
                "Tom gifted her an amber jar of honey scented with lemon blossoms.",
                "Mary brought three pots of lavender to support the rooftop hives.",
            ],
            "sampleAnswer": (
                "After retired teacher Tom set up two wooden beehives on his apartment roof, his downstairs neighbor Mary complained politely because she feared getting stung. "
                "Rather than arguing, Tom calmly explained that gentle honeybees rarely sting and added a tall bamboo fence to guide their flight high above her balcony. "
                "Still cautious, Mary kept her glass door closed until early summer, when her potted lemon tree suddenly bore far more plump fruit than in the past five years combined. "
                "Surprised and curious, she finally agreed to wear a mesh hat and watch the autumn harvest. "
                "When Tom gave her a warm amber jar of wildflower honey scented with her lemon blossoms, Mary laughed happily and brought three pots of blooming lavender to the roof the next weekend."
            ),
        },
    },
    {
        "id": "bank-008",
        "title": "古籍修复纸张工艺",
        "topic": "古籍修复纸张工艺",
        "difficulty": "challenge",
        "difficulty_label": "极限挑战",
        "video_query": "ancient book restoration paper library",
        "partA": {
            "text": (
                "Beneath quiet north-facing windows in a provincial archive, conservators rescue fragile thread-bound books from centuries of humidity and insects. "
                "Before touching any torn leaf, specialists match the fiber weight, grain direction, and gentle ivory tone using handmade mulberry paper. "
                "Minute strips are fastened with diluted wheat-starch paste so future scholars can reverse every repair safely without harming original ink. "
                "Humidified pages then rest slowly between thick absorbent boards under weighted marble blocks for forty-eight hours. "
                "While digital scanners capture crisp copies for online readers, patient hand restoration keeps the physical memory of printed scholarship alive for generations."
            ),
            "highlightSentence": (
                "Minute strips are fastened with diluted wheat-starch paste so future scholars can reverse every repair safely without harming original ink."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是省档案馆古籍修复师许宁。\n"
                "任务：(1) 与海外图书保护学者 David 探讨古籍手工修复工艺的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "mulberry paper（桑皮纸）",
                "wheat-starch paste（小麦淀粉浆糊）",
                "reversible（可逆的）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Why do you insist on cooking fresh wheat-starch paste every morning instead of using modern synthetic glue?"},
                {"speaker": "M", "text": "Synthetic glue turns yellow and brittle within decades. Fresh wheat-starch paste stays flexible, bonds naturally with mulberry fibers, and dissolves cleanly in warm water whenever a repair must be reversed."},
                {"speaker": "F", "text": "How do you prevent original dark ink from bleeding during gentle washing?"},
                {"speaker": "M", "text": "Before dampening any folio, we test the corner ink twice with a fine brush and distilled water. If a pigment softens even slightly, we switch immediately to dry surface cleaning."},
                {"speaker": "F", "text": "That careful testing certainly protects irreplaceable manuscripts from accidental damage."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们怎样把新桑皮纸染成与古籍相近的颜色？",
                    "keyPoints": ["dye", "mulberry paper", "match", "old book"],
                    "references": [
                        "How do you dye new mulberry paper to match the tone of old books?",
                        "What method do you use to match the color of new repair paper?",
                    ],
                    "computerReplyTranscript": "We steep roasted tea leaves and dried walnut shells to brew mild natural dyes. Each sheet dries flat on a cedar board so we can compare shades strictly in north daylight.",
                },
                {
                    "promptZh": "修复一册虫蛀严重的古籍通常要多久？",
                    "keyPoints": ["how long", "restore", "insect-damaged", "volume"],
                    "references": [
                        "How long does it usually take to restore a badly insect-damaged volume?",
                        "How much time is needed to repair one heavily damaged ancient book?",
                    ],
                    "computerReplyTranscript": "A sixty-page volume with dense wormholes can easily take three to four weeks of steady work. Every missing corner has to be trimmed carefully with a fine needle rather than scissors.",
                },
                {
                    "promptZh": "数字化扫描完成后还会继续保留原件吗？",
                    "keyPoints": ["keep originals", "after", "digital scanning"],
                    "references": [
                        "Do you still preserve the originals carefully after digital scanning?",
                        "What happens to the original books once they are digitally scanned?",
                    ],
                    "computerReplyTranscript": "Definitely. Digital scans protect the originals from frequent handling, while the repaired volumes rest quietly inside acid-free camphor boxes held steadily at fifty percent humidity all year round.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "Why does the team avoid modern synthetic glue?",
                    "keyPoints": ["turns yellow", "brittle"],
                    "references": ["Because it turns yellow and brittle within decades.", "It becomes yellow and brittle over time."],
                },
                {
                    "questionEn": "What do conservators do if original ink softens during testing?",
                    "keyPoints": ["dry surface cleaning"],
                    "references": ["They switch to dry surface cleaning.", "Dry surface cleaning."],
                },
                {
                    "questionEn": "What natural materials are brewed to dye new mulberry paper?",
                    "keyPoints": ["roasted tea leaves", "dried walnut shells"],
                    "references": ["Roasted tea leaves and dried walnut shells.", "Tea leaves and walnut shells."],
                },
                {
                    "questionEn": "What tool is used to trim missing corners of torn pages?",
                    "keyPoints": ["fine needle"],
                    "references": ["A fine needle.", "They trim them with a fine needle."],
                },
                {
                    "questionEn": "At what humidity level are repaired volumes stored in camphor boxes?",
                    "keyPoints": ["fifty percent"],
                    "references": ["Fifty percent humidity.", "Fifty percent."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：年轻学徒急于用胶带补好清代家谱反致渗黄，在老师傅带领下用温水剥离并完成手工补纸。",
            "keywords": [
                {"en": "genealogy", "zh": "家谱"},
                {"en": "clear tape", "zh": "透明胶带"},
                {"en": "yellow stain", "zh": "黄渍"},
                {"en": "steam brush", "zh": "蒸汽刷"},
                {"en": "mulberry strip", "zh": "桑皮纸条"},
            ],
            "storyTranscript": (
                "During his first month at the county archive, young apprentice Tom was trusted with cleaning a fragile local genealogy copied two centuries earlier. "
                "Late one rainy afternoon, while lifting a curled outer edge, his elbow accidentally brushed the page and tore a long crack beside a column of fine ink names. "
                "Terrified of disappointing the senior conservator, Tom briefly panicked and pressed a neat line of clear office tape behind the seam, thinking no one would spot the smooth patch. "
                "However, by the next morning, humidity had already begun turning the adhesive edges cloudy and stiff, leaving a faint yellow stain across the back margin. "
                "Realizing silence would only deepen the damage, Tom walked straight into the master's studio and confessed his mistake honestly. "
                "The elderly restorer nodded quietly instead of raising his voice. "
                "Together, they softened the sticky backing patiently with a tiny steam brush, lifted every millimeter safely without tearing a single fiber, and mended the seam properly using a feather-thin mulberry strip and fresh wheat paste. "
                "Pressed beneath marble overnight, the repaired leaf vanished seamlessly into the volume. "
                "Tom never sought a shortcut again, realizing real stewardship demands courage and slow precision."
            ),
            "keyPoints": [
                "Tom was an apprentice cleaning a two-century-old local genealogy.",
                "His elbow accidentally tore a long crack in a fragile outer page.",
                "Panicking, he hid the tear using clear office tape.",
                "Overnight humidity caused the tape to turn cloudy and leave a yellow stain.",
                "Tom bravely confessed the mistake to the senior conservator.",
                "The master used a tiny steam brush to lift the tape safely.",
                "They mended the tear properly with a thin mulberry strip and wheat paste.",
                "Pressed overnight, the page looked seamless and Tom learned true patience.",
            ],
            "sampleAnswer": (
                "While cleaning a two-hundred-year-old local genealogy as a new archive apprentice, Tom accidentally bumped a curled corner and tore a long crack in a fragile page. "
                "Scared of being blamed by the senior conservator, he secretly sealed the back seam with clear office tape. "
                "The next morning, however, damp air turned the tape stiff and left a faint yellow stain along the margin. "
                "Ashamed yet determined to be honest, Tom immediately walked into the studio and confessed his mistake. "
                "Instead of getting angry, the calm master helped him soften the glue with a tiny steam brush and peel it off safely. "
                "They then mended the tear with a feather-thin mulberry strip and fresh wheat-starch paste before pressing it beneath marble overnight. "
                "Seeing the seamless repair, Tom learned that true craftsmanship relies on honesty and slow patience."
            ),
        },
    },
    {
        "id": "bank-009",
        "title": "社区流浪猫驿站",
        "topic": "社区流浪猫驿站",
        "difficulty": "basic",
        "difficulty_label": "基础入门",
        "video_query": "cat shelter pet care park",
        "partA": {
            "text": (
                "Tucked behind the green hedges of a quiet housing block, three small wooden shelters keep stray cats warm in winter. "
                "Neighborhood families painted the slanted roofs pale blue and placed dry straw cushions safely inside each entrance. "
                "A neat chalkboard hangs on the garden post reminding visitors to pour fresh water and avoid leaving salty leftovers. "
                "Every evening at six, volunteer students tidy the feeding bowls and note which cats need a gentle checkup at the clinic. "
                "Since the station opened last autumn, ten healthy kittens have already found loving homes with nearby families. "
                "Kind planning helps pets and neighbors share calm sidewalks together."
            ),
            "highlightSentence": (
                "Since the station opened last autumn, ten healthy kittens have already found loving homes with nearby families."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是社区动物关爱小组组长林悦。\n"
                "任务：(1) 与新搬来的邻居 Sam 谈论社区流浪猫驿站的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "wooden shelter（木制猫屋）",
                "feeding bowl（食盆）",
                "adopt（领养）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Hi Lin! I saw the cute blue wooden houses behind Building C. Who takes care of the stray cats here?"},
                {"speaker": "F", "text": "Welcome to the neighborhood, Sam! Twelve families and several middle school students run the shelter together."},
                {"speaker": "M", "text": "That sounds very organized. Do the cats ever create noise or mess near the benches?"},
                {"speaker": "F", "text": "Almost never. We clean the bowls every evening at six and feed only dry cat food on washable rubber mats."},
                {"speaker": "M", "text": "I would love to stop by this weekend and lend a hand with cleaning."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "邻居平时可以捐哪些物品给猫驿站？",
                    "keyPoints": ["items", "neighbors", "donate", "shelter"],
                    "references": [
                        "What items can neighbors donate to the cat shelter?",
                        "Which supplies are helpful for neighbors to donate?",
                    ],
                    "computerReplyTranscript": "Clean cotton towels, unopened dry cat food, and small ceramic bowls are always helpful. Please never leave cooked bones or fresh milk because they can seriously upset the cats' delicate stomachs.",
                },
                {
                    "promptZh": "你们怎样控制社区流浪猫的数量？",
                    "keyPoints": ["control", "number", "stray cats"],
                    "references": [
                        "How do you control the number of stray cats in the community?",
                        "What do volunteers do to manage the stray cat population?",
                    ],
                    "computerReplyTranscript": "We partner with a local vet clinic on West Street to vaccinate and neuter every adult cat safely. Each month the clinic offers three free health checks for our volunteer group.",
                },
                {
                    "promptZh": "如果想领养一只小猫，需要经过什么流程？",
                    "keyPoints": ["steps", "adopt", "kitten"],
                    "references": [
                        "What are the steps to adopt a kitten from your station?",
                        "How can a family adopt one of the kittens here?",
                    ],
                    "computerReplyTranscript": "Interested families simply meet the kitten on Sunday afternoon, sign a simple care promise, and agree to install sturdy window screens at home to keep it completely safe indoors.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "Behind which building are the blue wooden houses located?",
                    "keyPoints": ["Building C"],
                    "references": ["Behind Building C.", "Building C."],
                },
                {
                    "questionEn": "How many families help run the shelter together?",
                    "keyPoints": ["twelve families"],
                    "references": ["Twelve families.", "Twelve."],
                },
                {
                    "questionEn": "Why should visitors never leave milk or cooked bones?",
                    "keyPoints": ["upset the cats' stomachs"],
                    "references": ["They can upset the cats' stomachs.", "Because they hurt the cats' stomachs."],
                },
                {
                    "questionEn": "How many free health checks does the clinic offer each month?",
                    "keyPoints": ["three"],
                    "references": ["Three free health checks.", "Three."],
                },
                {
                    "questionEn": "What must adopting families install at home for safety?",
                    "keyPoints": ["window screens"],
                    "references": ["Simple window screens.", "Window screens."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：寒夜里汤姆发现躲雨幼猫，用纸箱和热水袋临时照料并借社区群帮它找到温暖新家。",
            "keywords": [
                {"en": "rainy night", "zh": "雨夜"},
                {"en": "cardboard box", "zh": "纸箱"},
                {"en": "warm towel", "zh": "温热毛巾"},
                {"en": "notice board", "zh": "公告栏"},
                {"en": "new owner", "zh": "新主人"},
            ],
            "storyTranscript": (
                "Walking home from evening basketball practice on a cold rainy night, Tom heard a tiny trembling meow beneath a parked scooter near his building gate. "
                "Shining his phone flashlight gently under the dark seat, he discovered a muddy orange kitten shivering beside an empty puddle. "
                "Knowing the heavy storm would last until dawn, Tom slipped off his dry sports jacket, wrapped the little creature loosely, and hurried upstairs to the sheltered hallway balcony. "
                "His parents quickly brought out a sturdy cardboard box, lined the bottom with a clean warm towel, and placed a shallow dish of lukewarm water in the corner. "
                "After resting quietly for an hour, the dry kitten finally curled up on the soft cloth and began purring softly beside the door. "
                "The next afternoon, Tom took a bright smiling photo, added his mother's phone number, and posted a neat note on the neighborhood notice board beside the bakery. "
                "Before dinner, a kind music teacher who lived two quiet streets away arrived carrying a soft carrier basket filled with fleece blankets. "
                "She thanked Tom warmly, promised to send monthly photos, and happily became the grateful kitten's new owner that very same evening."
            ),
            "keyPoints": [
                "Tom heard a trembling kitten beneath a scooter on a cold rainy night.",
                "He wrapped the muddy kitten in his dry sports jacket and took it home.",
                "His parents prepared a cardboard box lined with a warm towel and lukewarm water.",
                "After resting, the kitten dried off and purred softly.",
                "Tom posted a photo and his mother's phone number on the neighborhood notice board.",
                "A kind music teacher visited with a carrier basket before dinner.",
                "She adopted the kitten and promised to send monthly photos.",
            ],
            "sampleAnswer": (
                "On a cold rainy night after basketball practice, Tom discovered a shivering orange kitten hiding beneath a parked scooter near his building gate. "
                "He wrapped it gently in his dry sports jacket and hurried upstairs to his family's sheltered balcony. "
                "His parents quickly helped make a cozy bed from a cardboard box, a warm clean towel, and a small dish of lukewarm water. "
                "Within an hour, the dry kitten calmed down and began purring happily. "
                "The next afternoon, Tom posted a clear photo on the neighborhood notice board beside the bakery with his mother's contact number. "
                "Before dinnertime, a friendly music teacher living two streets away arrived with a soft carrier basket, adopted the kitten, and promised to share cheerful updates every month."
            ),
        },
    },
    {
        "id": "bank-010",
        "title": "山谷天文观星营地",
        "topic": "山谷天文观星营地",
        "difficulty": "standard",
        "difficulty_label": "标准实战",
        "video_query": "starry night sky telescope mountain",
        "partA": {
            "text": (
                "Thirty kilometers beyond the nearest highway lights, a high mountain valley welcomes amateur stargazers every clear weekend. "
                "Soft red lamps guide visitors carefully along gravel paths so bright glare never harms their night vision. "
                "Local science guides set up six portable telescopes across the grassy meadow before sunset cools the stones. "
                "As darkness deepens, glowing silver bands of the Milky Way appear right between two quiet cedar ridges. "
                "Students sketch star patterns in dark notebooks and listen calmly to stories about ancient navigation. "
                "For one peaceful evening, the wide sky reminds city guests how small and connected our planet feels."
            ),
            "highlightSentence": (
                "Soft red lamps guide visitors carefully along gravel paths so bright glare never harms their night vision."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是山谷观星营地志愿领队陈宇。\n"
                "任务：(1) 与天文社新成员 Lucy 谈论周末山谷观星营地的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "telescope（望远镜）",
                "Milky Way（银河）",
                "night vision（夜视力）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Chen Yu, why do all the ground lamps along the meadow shine red instead of white?"},
                {"speaker": "M", "text": "White flashlights reset your eyes immediately, so it takes nearly twenty minutes to see faint stars again. Soft red light protects everyone's night vision while keeping the gravel path safe."},
                {"speaker": "F", "text": "That makes complete sense! How many students can camp on the hill each Friday?"},
                {"speaker": "M", "text": "We limit each session to twenty-four campers so the meadow stays quiet and every student gets plenty of time behind our six telescopes."},
                {"speaker": "F", "text": "I can't wait to try spotting the Milky Way this Friday evening."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "学生参加观星营需要自带哪些保暖装备？",
                    "keyPoints": ["warm gear", "students", "bring", "camp"],
                    "references": [
                        "What warm gear should students bring to the stargazing camp?",
                        "What warm clothes do campers need to pack for the valley?",
                    ],
                    "computerReplyTranscript": "Even in August, valley temperatures drop near twelve degrees after midnight. We strongly advise everyone to bring a windproof jacket, thick wool socks, and a thermos filled with warm ginger tea.",
                },
                {
                    "promptZh": "如果当晚突然阴云密布，活动怎么安排？",
                    "keyPoints": ["suddenly turns cloudy", "backup plan"],
                    "references": [
                        "What is the backup plan if the night sky suddenly turns cloudy?",
                        "How do you handle the activity if clouds cover the stars?",
                    ],
                    "computerReplyTranscript": "We gather inside the timber lodge for an indoor sky-map workshop and a short talk on ancient meteorite rocks. Campers can also test telescope lenses safely under the wide porch roof.",
                },
                {
                    "promptZh": "新手用肉眼最容易先认出哪颗亮星？",
                    "keyPoints": ["brightest star", "beginners", "spot first"],
                    "references": [
                        "Which bright star is easiest for beginners to spot first?",
                        "What easy constellation or star should beginners look for first?",
                    ],
                    "computerReplyTranscript": "Beginners love finding Vega near the top of the summer sky because its icy blue glow stands out sharply. From there, it is simple to trace the bright Summer Triangle.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How long does it take eyes to adjust back after seeing white light?",
                    "keyPoints": ["nearly twenty minutes"],
                    "references": ["Nearly twenty minutes.", "About twenty minutes."],
                },
                {
                    "questionEn": "How many campers are allowed in each Friday session?",
                    "keyPoints": ["twenty-four"],
                    "references": ["Twenty-four campers.", "Twenty-four."],
                },
                {
                    "questionEn": "How low can valley temperatures drop after midnight in August?",
                    "keyPoints": ["twelve degrees"],
                    "references": ["Near twelve degrees.", "Twelve degrees."],
                },
                {
                    "questionEn": "Where do campers go for the workshop if the sky turns cloudy?",
                    "keyPoints": ["timber lodge"],
                    "references": ["Inside the timber lodge.", "The timber lodge."],
                },
                {
                    "questionEn": "Which bright star helps beginners trace the Summer Triangle?",
                    "keyPoints": ["Vega"],
                    "references": ["Vega.", "They look for Vega first."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：玛丽在山谷观星夜遇大雾失望，凌晨守到云散瞬间看见流星雨并拍下珍贵合影。",
            "keywords": [
                {"en": "thick fog", "zh": "浓雾"},
                {"en": "wooden porch", "zh": "木廊"},
                {"en": "hot cocoa", "zh": "热可可"},
                {"en": "shooting star", "zh": "流星"},
                {"en": "sketchbook", "zh": "素描本"},
            ],
            "storyTranscript": (
                "Mary had dreamed for many months about watching a real summer meteor shower from the quiet mountain valley outside her busy city. "
                "On Friday afternoon, she packed her warm jacket, red flashlight, and favorite sketchbook, arriving eagerly beside the green meadow well before dusk. "
                "Unfortunately, an unexpected damp breeze rolled quietly up the narrow canyon just after dinner, covering the entire grassy field in thick white fog. "
                "By ten o'clock, most discouraged campers folded up their canvas chairs and climbed silently back into the timber lodge to sleep. "
                "Instead of giving up early, Mary sat calmly on the wooden porch beside the patient camp guide, sipping a warm mug of steaming hot cocoa while checking the changing wind direction. "
                "Right around one in the morning, the valley breeze shifted sharply toward the river, sweeping the heavy mist apart like pale curtains. "
                "Above the dark pine ridges, thousands of crystal stars burst clearly across the wide sky. "
                "Within ten joyful minutes, three silver shooting stars streaked overhead, leaving Mary breathless with pure wonder. "
                "She quickly woke two close friends and captured the glowing night above their open sketchbook before drifting happily back indoors."
            ),
            "keyPoints": [
                "Mary traveled to the mountain valley hoping to watch a summer meteor shower.",
                "After dinner, thick fog covered the meadow and hid all the stars.",
                "Most campers went to sleep in disappointment by ten o'clock.",
                "Mary waited patiently on the wooden porch drinking hot cocoa with the guide.",
                "Around one in the morning, the wind shifted and cleared the fog away.",
                "Three bright shooting stars flashed across the clear starry sky.",
                "Mary woke two friends and recorded the moment beside her sketchbook.",
            ],
            "sampleAnswer": (
                "Mary had looked forward to watching a bright summer meteor shower in a quiet mountain valley for months. "
                "She carefully packed her warm jacket, red flashlight, and favorite sketchbook, yet thick white fog rolled over the meadow right after dinner. "
                "By ten o'clock, nearly every discouraged camper gave up and went back inside the timber lodge to sleep. "
                "Mary stayed patiently on the wooden porch beside the camp guide, sipping warm hot cocoa and watching the changing breeze. "
                "At about one in the morning, the wind turned and swept the mist away, revealing a sparkling starry sky. "
                "Three bright shooting stars flashed overhead within minutes, and Mary hurried to wake two friends so they could share the unforgettable view together."
            ),
        },
    },
    {
        "id": "bank-011",
        "title": "岭南竹编非遗传承",
        "topic": "岭南竹编非遗传承",
        "difficulty": "advanced",
        "difficulty_label": "进阶突破",
        "video_query": "bamboo forest weaving craft basket",
        "partA": {
            "text": (
                "Inside a sunlit courtyard surrounded by rustling groves, an elderly artisan splits fresh green bamboo into paper-thin strips. "
                "Each slender stalk is soaked in clear stream water for three days so it bends cleanly without cracking under firm pressure. "
                "Hands shaped by fifty winters guide glossy ribbons over and under in geometric hexagons that grow stronger with every tightened knot. "
                "Historically, villagers depended on these breathable baskets to carry warm rice cakes, store dried tea, and shade summer lanterns. "
                "Now young architects weave traditional bamboo skins onto modern lampshades, turning quiet rural heritage into functional everyday art."
            ),
            "highlightSentence": (
                "Now young architects weave traditional bamboo skins onto modern lampshades, turning quiet rural heritage into functional everyday art."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是岭南竹编合作社设计师吴桐。\n"
                "任务：(1) 与文化杂志记者 Oliver 谈论传统竹编现代创新的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "bamboo strip（竹篾）",
                "hexagon（六边形）",
                "lampshade（灯罩）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Welcome to our courtyard workshop, Oliver. Every lampshade here begins with mountain bamboo cut in late autumn when sugar levels inside the stalk are lowest."},
                {"speaker": "F", "text": "Why does low sugar matter so much when choosing mature bamboo?"},
                {"speaker": "M", "text": "Less sugar means insects ignore the finished basket naturally, so we avoid chemical coatings completely. Even after drying for twenty years, the woven frame keeps its warm honey gloss."},
                {"speaker": "F", "text": "How long does it take to weave a single curved lampshade by hand?"},
                {"speaker": "M", "text": "About two full days, because our craftsmen trim every millimeter-wide strip evenly with a curved iron knife."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "年轻人学习基础竹编通常需要多久？",
                    "keyPoints": ["how long", "young learners", "basic bamboo weaving"],
                    "references": [
                        "How long does it usually take young learners to master basic bamboo weaving?",
                        "How much time do beginners need to learn simple bamboo patterns?",
                    ],
                    "computerReplyTranscript": "About three weekends of steady practice is enough to weave a neat fruit tray. Mastering open six-sided patterns cleanly without awkward gaps takes at least half a full year.",
                },
                {
                    "promptZh": "竹编灯具在潮湿的南方夏天会发霉吗？",
                    "keyPoints": ["bamboo lamps", "get moldy", "humid summer"],
                    "references": [
                        "Do these bamboo lamps get moldy during humid southern summers?",
                        "How do you prevent the woven lampshades from growing mold in summer?",
                    ],
                    "computerReplyTranscript": "We steam the raw strips in boiling salted water first and dry them gently above warm charcoal. That traditional step seals natural bamboo fibers tightly against damp coastal summer air.",
                },
                {
                    "promptZh": "合作社平时会走进本地中小学开体验课吗？",
                    "keyPoints": ["offer workshops", "local schools"],
                    "references": [
                        "Does your cooperative offer hands-on workshops at local schools?",
                        "Will your craftsmen visit nearby schools to teach students?",
                    ],
                    "computerReplyTranscript": "Yes, every Friday afternoon two retired weavers bring rounded practice strips to twelve nearby schools so younger students can build simple wooden-base desk pen holders safely with guidance.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When is the mountain bamboo cut for the workshop?",
                    "keyPoints": ["late autumn"],
                    "references": ["In late autumn.", "Late autumn."],
                },
                {
                    "questionEn": "How long does it take to weave one curved lampshade?",
                    "keyPoints": ["two full days"],
                    "references": ["About two full days.", "Two days."],
                },
                {
                    "questionEn": "What can a learner weave after three weekends of practice?",
                    "keyPoints": ["fruit tray"],
                    "references": ["A neat fruit tray.", "A fruit tray."],
                },
                {
                    "questionEn": "How are raw strips treated to prevent summer mold?",
                    "keyPoints": ["boiling salted water", "warm charcoal"],
                    "references": ["Steamed in boiling salted water and dried above warm charcoal.", "Boiled in salted water and dried over charcoal."],
                },
                {
                    "questionEn": "What simple item do students make during Friday school workshops?",
                    "keyPoints": ["desk pen holders"],
                    "references": ["Simple desk pen holders.", "Pen holders."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：汤姆用纸模设计竹编提灯屡次散架，向村中老师傅请教柔韧折角后在市集大受欢迎。",
            "keywords": [
                {"en": "lantern", "zh": "灯笼"},
                {"en": "snapped strips", "zh": "断裂竹篾"},
                {"en": "water basin", "zh": "水盆"},
                {"en": "hexagon knot", "zh": "六角结"},
                {"en": "night market", "zh": "夜市"},
            ],
            "storyTranscript": (
                "Working hard on a graduation craft project, design student Tom sketched an airy bamboo lantern meant to cast leaf-like shadows across white apartment walls. "
                "Confident from digital modeling classes, he ordered neat dry bamboo bundles online and spent three sleepless evenings bending strips around a stiff paper mold. "
                "Yet every single frame snapped loudly at the tightest curve, scattering splintered sticks across his quiet studio floor. "
                "Frustrated and running short on time, Tom boarded an early morning bus to visit a sunlit courtyard workshop recommended by his professor. "
                "An elderly weaver inspected the snapped strips gently, smiled warmly, and dropped them straight into a wide water basin before showing Tom how to scrape the green outer skin lightly. "
                "He then demonstrated a century-old hexagon knot that spreads tension naturally without glue or thin wire. "
                "Under the master's calm gaze, Tom wove his soaked ribbons patiently until dusk, watching the glowing cage lock smoothly into a graceful shape. "
                "Two weeks later, when Tom displayed his warm bamboo lantern at the lively city night market, curious visitors crowded eagerly around his wooden table and invited him to teach beginners."
            ),
            "keyPoints": [
                "Tom designed a bamboo lantern meant to cast leaf shadows for his graduation project.",
                "He bent dry bamboo strips around a stiff mold, but every frame snapped.",
                "Running short on time, he took a bus to a village courtyard workshop.",
                "An elderly weaver soaked the strips in a water basin and scraped them gently.",
                "The master taught him a traditional hexagon knot that holds tension without glue.",
                "Tom patiently finished a strong woven lantern frame by dusk.",
                "At the night market, visitors loved his lantern and asked him to teach.",
            ],
            "sampleAnswer": (
                "For his graduation craft project, Tom designed an airy bamboo lantern to cast soft leaf shadows across walls. "
                "However, the dry bamboo strips he ordered online kept snapping loudly whenever he bent them around a stiff paper mold. "
                "Worried about his deadline, he rode a morning bus to visit an elderly craftsman in a nearby village courtyard. "
                "The master smiled gently, soaked the strips in a wide water basin, and taught him how to weave a traditional hexagon knot that locks tightly without glue. "
                "Following the advice carefully, Tom completed a sturdy, graceful lantern frame by dusk. "
                "Two weeks later, his glowing design became a huge hit at the city night market, and curious visitors even asked him to hold beginner lessons."
            ),
        },
    },
    {
        "id": "bank-012",
        "title": "珊瑚礁海底育苗场",
        "topic": "珊瑚礁海底育苗场",
        "difficulty": "challenge",
        "difficulty_label": "极限挑战",
        "video_query": "coral reef underwater diving ocean",
        "partA": {
            "text": (
                "Ten meters below sunlit tropical waves, marine biologists tend rows of delicate coral nurseries anchored gently over bright sand. "
                "Each suspended frame holds dozens of tiny broken fragments rescued after severe summer storms tore across shallow reefs. "
                "Divers brush away fast-growing algae twice a week using soft toothbrushes so sunlight reaches every living branch unhindered. "
                "Once a fragment doubles in size over twelve quiet months, teams transplant it onto bare volcanic rock using harmless mineral cement. "
                "Gradually, returning parrotfish and darting damselfish transform silent sandy patches back into thriving underwater cities that soften coastal storm waves."
            ),
            "highlightSentence": (
                "Once a fragment doubles in size over twelve quiet months, teams transplant it onto bare volcanic rock using harmless mineral cement."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是海洋生态研究员林深。\n"
                "任务：(1) 与水下摄影师 Claire 探讨珊瑚礁育苗修复工程的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "coral nursery（珊瑚育苗床）",
                "algae（海藻）",
                "fragment（碎片）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Seeing these hanging coral ropes underwater feels like swimming inside a glass garden. Why do you suspend the frames above the sand?"},
                {"speaker": "M", "text": "Strong currents move sand grains constantly across the sea floor, which can smother fragile young corals. Hanging them two meters higher keeps clear seawater flowing around every polyp."},
                {"speaker": "F", "text": "Do the divers actually harvest healthy wild branches to stock these nursery lines?"},
                {"speaker": "M", "text": "Never. We only rescue broken storm fragments lying loosely on the seabed that would otherwise die within a few days."},
                {"speaker": "F", "text": "Rescuing storm fragments sounds far kinder to the existing reef ecosystem."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "水温升高对育苗珊瑚有什么影响？",
                    "keyPoints": ["rising water temperatures", "affect", "nursery corals"],
                    "references": [
                        "How do rising water temperatures affect the nursery corals?",
                        "What happens to young corals when sea temperatures rise?",
                    ],
                    "computerReplyTranscript": "Prolonged warmth above thirty degrees causes corals to lose their colorful algae partners and turn pale white. When heat waves arrive, we carefully lower the adjustable ropes four meters deeper.",
                },
                {
                    "promptZh": "普通潜水爱好者能否申请加入清理志愿队？",
                    "keyPoints": ["certified divers", "apply", "volunteer cleanup"],
                    "references": [
                        "Can recreational divers apply to join the cleanup volunteer team?",
                        "How can ordinary divers help clean the coral nursery?",
                    ],
                    "computerReplyTranscript": "Certified divers with strong buoyancy control can join our Saturday cleaning dives after one short briefing. Beginners who cannot hover steadily risk brushing delicate coral tips accidentally during the dive.",
                },
                {
                    "promptZh": "你们怎样长期追踪移植后的珊瑚存活率？",
                    "keyPoints": ["track", "survival rate", "transplanted corals"],
                    "references": [
                        "How do you track the survival rate of transplanted corals long term?",
                        "What methods help you monitor transplanted corals over time?",
                    ],
                    "computerReplyTranscript": "We tag each reef block with a numbered steel pin and capture matching wide-angle photos every season. Computer grids then measure millimeter growth without ever touching the living reef.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How high above the sandy seabed do the nursery frames hang?",
                    "keyPoints": ["two meters"],
                    "references": ["Two meters higher.", "Two meters above the sand."],
                },
                {
                    "questionEn": "Where do divers collect coral fragments for the nursery lines?",
                    "keyPoints": ["broken storm fragments"],
                    "references": ["From broken storm fragments lying on the seabed.", "Storm fragments lying on the sand."],
                },
                {
                    "questionEn": "How much deeper do divers lower the ropes during heat waves?",
                    "keyPoints": ["four meters deeper"],
                    "references": ["Four meters deeper.", "Four meters."],
                },
                {
                    "questionEn": "What skill must volunteer divers demonstrate before joining cleanups?",
                    "keyPoints": ["strong buoyancy control"],
                    "references": ["Strong buoyancy control.", "Good buoyancy control."],
                },
                {
                    "questionEn": "What tool marks each reef block for seasonal photo tracking?",
                    "keyPoints": ["numbered steel pin"],
                    "references": ["A numbered steel pin.", "Numbered steel pins."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：玛丽在强台风后发现育苗架断裂，顶住水流急流与队员抢救上百株珊瑚并在半年后迎来小鱼回归。",
            "keywords": [
                {"en": "typhoon", "zh": "台风"},
                {"en": "snapped cable", "zh": "断裂缆绳"},
                {"en": "mesh crate", "zh": "网箱"},
                {"en": "mineral cement", "zh": "矿物水泥"},
                {"en": "blue fish", "zh": "蓝鱼"},
            ],
            "storyTranscript": (
                "Three days after a fierce autumn typhoon churned the southern bay, marine intern Mary zipped up her wet suit and descended anxiously toward the team's prize coral nursery. "
                "Even before clearing the green mist, her heart dropped at what waited below: a snapped anchor cable had tipped the largest steel frame sideways into shifting silt. "
                "Over one hundred fragile pink fragments lay scattered half-buried across the dark sand, losing precious sunlight by the hour. "
                "Fighting exhaustion and strong return currents, Mary signaled her dive partner calmly and began scooping every unbroken piece gently into a floating mesh crate. "
                "For two steady mornings, the pair scrubbed smothering mud away carefully with soft brushes, re-tied steel ropes tight, and secured the healthiest branches onto bare reef stone using harmless mineral cement. "
                "Because the bay stayed cloudy afterward, Mary spent weeks doubting whether the stressed colony could recover. "
                "Six months later, swimming back through sunlit blue water with her waterproof camera, she smiled wide behind her mask. "
                "Tiny bright yellow buds crowned nearly every rescued tip, while dozens of glittering blue fish darted peacefully among the living branches."
            ),
            "keyPoints": [
                "Three days after a typhoon, Mary dove down to inspect the coral nursery.",
                "A snapped anchor cable had tipped the largest frame into shifting sand.",
                "Over one hundred fragile coral fragments lay scattered and half-buried.",
                "Mary and her partner carefully collected unbroken fragments into a mesh crate.",
                "Over two mornings, they cleaned mud off, re-tied ropes, and cemented branches onto reef stone.",
                "Mary worried for weeks because cloudy water made recovery uncertain.",
                "Six months later, bright new buds appeared on almost every rescued tip.",
                "Dozens of glittering blue fish had returned to live among the healthy branches.",
            ],
            "sampleAnswer": (
                "Three days after a strong typhoon hit the southern bay, marine intern Mary dove down anxiously to check her team's coral nursery. "
                "She was shocked to see a snapped anchor cable had tipped the main frame into the sand, scattering over a hundred fragile fragments. "
                "Staying calm against strong return currents, Mary and her dive partner lifted the unbroken pieces gently into a mesh crate. "
                "For two steady mornings, they brushed off the mud, repaired the ropes, and anchored healthy branches to bare rock with harmless mineral cement. "
                "Mary worried for weeks about their survival in cloudy water. "
                "Six months later, however, she returned to find bright new tips growing across the reef and dozens of glittering blue fish swimming safely among the branches."
            ),
        },
    },
    {
        "id": "bank-013",
        "title": "清晨社区烘焙工坊",
        "topic": "清晨社区烘焙工坊",
        "difficulty": "basic",
        "difficulty_label": "基础入门",
        "video_query": "bakery bread dough oven morning",
        "partA": {
            "text": (
                "Long before the earliest bus rounds the corner, warm lights glow inside a small bakery along Maple Street. "
                "Bakers dust wooden counters with fine white flour and shape soft dough rolls that rested overnight in cool air. "
                "The gentle scent of toasted sesame and sweet oats soon drifts across the lane, greeting joggers and sleepy pupils. "
                "Instead of wrapping every loaf in plastic bags, regular shoppers bring clean cloth pouches from home each week. "
                "Any leftover bread at dusk goes neatly into paper sacks for elderly neighbors living alone across the street. "
                "Simple warmth makes mornings taste brighter together."
            ),
            "highlightSentence": (
                "Any leftover bread at dusk goes neatly into paper sacks for elderly neighbors living alone across the street."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是社区烘焙工坊小店主陈安。\n"
                "任务：(1) 与留学生 Kate 谈论清晨手工烘焙工坊的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "dough（面团）",
                "cloth pouch（布袋）",
                "sesame（芝麻）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Your bread always smells wonderful! What time do you arrive at the bakery each morning?"},
                {"speaker": "M", "text": "I unlock the door at five o'clock sharp so the first tray of sesame rolls comes out hot at half past six."},
                {"speaker": "F", "text": "That is really early! Why do shoppers bring their own cloth pouches?"},
                {"speaker": "M", "text": "We offer a two-yuan discount to anyone who skips single-use plastic bags. Last month we saved nearly nine hundred bags."},
                {"speaker": "F", "text": "That is a clever way to reduce waste while rewarding loyal neighbors."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "店里最受学生欢迎的面包是什么？",
                    "keyPoints": ["most popular", "bread", "students"],
                    "references": [
                        "What kind of bread is most popular among students?",
                        "Which bread do local students buy most often?",
                    ],
                    "computerReplyTranscript": "Students love our warm oat buns filled with roasted sweet potato. They are soft, light on sugar, and stay fresh and tasty inside a heavy backpack until lunch break.",
                },
                {
                    "promptZh": "周末有教孩子揉面团的小课堂吗？",
                    "keyPoints": ["weekend classes", "teach children", "shape dough"],
                    "references": [
                        "Do you hold weekend classes to teach children how to shape dough?",
                        "Are there any baking classes for kids on weekends?",
                    ],
                    "computerReplyTranscript": "Yes, every Sunday afternoon from three to four we welcome eight cheerful children to shape animal buns. Parents only cover the small material cost of white flour and fresh eggs.",
                },
                {
                    "promptZh": "晚上没卖完的面包会怎么处理？",
                    "keyPoints": ["leftover bread", "evening"],
                    "references": [
                        "What do you do with leftover bread in the evening?",
                        "How do you handle unsold loaves before closing?",
                    ],
                    "computerReplyTranscript": "We pack unsold loaves cleanly into brown paper sacks at seven thirty every evening and drop them off at the warm community senior center just two blocks down the street.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "When does the first tray of sesame rolls come out of the oven?",
                    "keyPoints": ["half past six"],
                    "references": ["At half past six.", "Six thirty in the morning."],
                },
                {
                    "questionEn": "How much discount does a shopper get for bringing a cloth pouch?",
                    "keyPoints": ["two yuan"],
                    "references": ["Two yuan.", "A two-yuan discount."],
                },
                {
                    "questionEn": "What filling goes inside the popular oat buns?",
                    "keyPoints": ["roasted sweet potato"],
                    "references": ["Roasted sweet potato.", "Sweet potato."],
                },
                {
                    "questionEn": "How many children can join each Sunday baking class?",
                    "keyPoints": ["eight children"],
                    "references": ["Eight children.", "Eight."],
                },
                {
                    "questionEn": "Where are unsold loaves delivered at seven thirty?",
                    "keyPoints": ["community senior center"],
                    "references": ["To the community senior center.", "The senior center two blocks away."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：汤姆帮阿姨看店忘调闹钟导致面团发过头，灵机一动改成薄脆烤片赢得顾客一致好评。",
            "keywords": [
                {"en": "alarm clock", "zh": "闹钟"},
                {"en": "oversized dough", "zh": "发过头面团"},
                {"en": "oven", "zh": "烤箱"},
                {"en": "crispy slices", "zh": "脆片"},
                {"en": "lemon tea", "zh": "柠檬茶"},
            ],
            "storyTranscript": (
                "During winter vacation, Tom volunteered to open his aunt's cozy corner bakery while she rested quietly at home with a mild cold. "
                "The night before, he carefully reviewed every baking step and prepared two huge bowls of soft oat dough to rise gently inside the cool wooden cupboard. "
                "Exhausted from studying, however, Tom accidentally silenced his alarm clock and rushed downstairs forty minutes behind schedule. "
                "When he opened the cupboard door, he gasped: the oversized dough had climbed right over the rims and lost the light spring needed for tall loaves. "
                "With hungry morning commuters already lining up outside the foggy glass window, Tom took a steady breath instead of throwing the heavy bowls away. "
                "Remembering a quick recipe from cooking class, he flattened the soft dough thinly onto brushed metal trays, sprinkled crushed sesame seeds with light golden honey, and slid everything neatly into the hot oven. "
                "Fifteen minutes later, crisp golden slices emerged smelling wonderfully warm. "
                "He offered fresh samples beside cups of hot lemon tea while apologizing honestly. "
                "Surprisingly, neighbors praised the new crunch so eagerly that his aunt happily kept it on the morning menu."
            ),
            "keyPoints": [
                "Tom volunteered to open his aunt's bakery during winter vacation.",
                "He forgot his alarm and arrived forty minutes late.",
                "The oat dough had over-risen and could not make tall loaves.",
                "Commuters were already waiting outside, so Tom stayed calm.",
                "He flattened the dough thinly, added sesame and honey, and baked crispy slices.",
                "He served warm samples with lemon tea and apologized honestly.",
                "Customers loved the crispy slices so much his aunt added them to the menu.",
            ],
            "sampleAnswer": (
                "One winter morning during vacation, Tom opened his aunt's small corner bakery while she rested at home sick. "
                "Tired from studying, he accidentally turned off his alarm clock and woke up forty minutes behind schedule. "
                "The prepared oat dough had already risen far over the bowls and could no longer bake into tall normal loaves. "
                "Rather than wasting it while hungry customers waited outside the glass, Tom rolled the dough flat onto metal trays, brushed on sesame seeds and honey, and baked golden crispy slices. "
                "He handed out warm samples with hot lemon tea and explained honestly what had happened. "
                "To his great surprise, the neighbors loved the crunchy snack so eagerly that his aunt kept it on the permanent morning menu."
            ),
        },
    },
    {
        "id": "bank-014",
        "title": "老城墙雨燕栖息保护",
        "topic": "老城墙雨燕栖息保护",
        "difficulty": "standard",
        "difficulty_label": "标准实战",
        "video_query": "historic stone wall birds sky",
        "partA": {
            "text": (
                "Every late spring, hundreds of graceful swifts return from long southern journeys to nest inside narrow cracks along the ancient stone city wall. "
                "Their slender curved wings slice quietly across twilight skies as they chase insects high above tiled courtyard roofs. "
                "When engineers planned urgent repairs for loose outer bricks, local bird lovers spoke gently about protecting the summer families. "
                "Together, they mapped every occupied opening and paused heavy scaffolding until young chicks learned to fly freely in August. "
                "Special hollow bricks now shelter future broods safely without weakening the historic monument. "
                "Thoughtful care allows old stone and wild wings to share the same horizon."
            ),
            "highlightSentence": (
                "Together, they mapped every occupied opening and paused heavy scaffolding until young chicks learned to fly freely in August."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是古建保护志愿研究员林夏。\n"
                "任务：(1) 与城市规划师 Jack 谈论老城墙雨燕栖息地保护的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "swift（雨燕）",
                "scaffolding（脚手架）",
                "hollow brick（空心巢砖）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Hi Jack! Our repair team moved the brick maintenance schedule from May to September specifically for the returning swifts."},
                {"speaker": "F", "text": "That sounds very thoughtful. Did delaying the wall repair slow down safety inspections?"},
                {"speaker": "M", "text": "Not really. We inspected loose stones quietly from ground binoculars in April and only sealed empty cracks once every young bird flew south in late August."},
                {"speaker": "F", "text": "How many active nests did your volunteers count along the west gate?"},
                {"speaker": "M", "text": "Forty-eight nests in total, almost ten more than we counted two years ago."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "新型空心巢砖是怎样保护雨燕的？",
                    "keyPoints": ["hollow bricks", "protect", "swifts"],
                    "references": [
                        "How do the new hollow bricks protect the swifts?",
                        "What makes those special hollow bricks safe for nesting birds?",
                    ],
                    "computerReplyTranscript": "Each brick hides a narrow outer slot only four centimeters wide, which lets nimble swifts slip in easily while blocking larger predators and driving summer rain from entering the dry nest.",
                },
                {
                    "promptZh": "游客在城墙下拍照时需要注意什么？",
                    "keyPoints": ["visitors", "pay attention to", "taking photos"],
                    "references": [
                        "What should visitors pay attention to when taking photos beneath the wall?",
                        "What rules should photographers follow near the nesting wall?",
                    ],
                    "computerReplyTranscript": "Please turn off camera flashes and avoid flying small drones within thirty meters of the stone arches. Sudden buzzing noises can frighten parent birds away from their hungry chicks.",
                },
                {
                    "promptZh": "学校会组织学生来观察这些夏候鸟吗？",
                    "keyPoints": ["schools", "organize students", "observe", "swifts"],
                    "references": [
                        "Do local schools organize students to observe the swifts?",
                        "Are students invited to watch these summer birds along the wall?",
                    ],
                    "computerReplyTranscript": "Yes, every June evening biology classes gather peacefully along the moat garden with quiet notebooks to record graceful flight loops during the twenty-minute golden sunset rush above the wall.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "To which month did the team move the brick maintenance schedule?",
                    "keyPoints": ["September"],
                    "references": ["September.", "From May to September."],
                },
                {
                    "questionEn": "How many active nests were counted along the west gate?",
                    "keyPoints": ["forty-eight"],
                    "references": ["Forty-eight nests.", "Forty-eight."],
                },
                {
                    "questionEn": "How wide is the narrow outer slot on each hollow brick?",
                    "keyPoints": ["four centimeters"],
                    "references": ["Four centimeters wide.", "Four centimeters."],
                },
                {
                    "questionEn": "How far away from the stone arches must small drones stay?",
                    "keyPoints": ["thirty meters"],
                    "references": ["Thirty meters.", "At least thirty meters away."],
                },
                {
                    "questionEn": "Where do biology classes gather in June to record flight loops?",
                    "keyPoints": ["moat garden"],
                    "references": ["Along the moat garden.", "The moat garden."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：玛丽在城墙脚下救起跌落的雨燕雏鸟，联系救护站悉心放飞后次年重逢环志鸟群。",
            "keywords": [
                {"en": "stone wall", "zh": "石城墙"},
                {"en": "shoebox", "zh": "鞋盒"},
                {"en": "rescue center", "zh": "救护站"},
                {"en": "leg band", "zh": "脚环"},
                {"en": "sunset", "zh": "日落"},
            ],
            "storyTranscript": (
                "Walking beside the historic stone wall after a windy June shower, Mary noticed a dark fluttering shadow lying helplessly near wet green ivy. "
                "Stepping closer carefully, she spotted a young swift chick whose long slender wings looked tangled and far too weak to lift cleanly from flat ground. "
                "Knowing curious stray cats roamed the narrow lane at dusk, Mary gently tucked the tiny bird inside a tissue-lined shoebox with neat air holes punched along the lid. "
                "Instead of trying to feed wet bread or tap water, she searched online for the city wildlife rescue center and rushed there well before closing time. "
                "A cheerful veterinarian examined both delicate wings carefully, confirmed zero broken bones, and warmly praised Mary for keeping the frightened bird quiet, warm, and dark. "
                "Before releasing the healthy swift two weeks later atop the high stone watchtower, specialists slipped a feather-light silver leg band around its ankle to track future journeys. "
                "The very next spring, watching graceful birds circle the wall at golden sunset, Mary raised her binoculars and gladly spotted that familiar shining mark swooping overhead, welcoming her small winged friend safely home."
            ),
            "keyPoints": [
                "After a windy shower, Mary found a helpless young swift near the stone wall.",
                "She placed it safely in a tissue-lined shoebox with air holes to avoid cats.",
                "She refused to feed bread or water and hurried to the wildlife rescue center.",
                "The vet checked its wings, found no broken bones, and praised Mary's careful handling.",
                "Two weeks later, the center attached a tiny silver leg band and released it.",
                "The next spring, Mary watched the sunset through binoculars near the wall.",
                "She spotted the familiar banded swift flying smoothly back home.",
            ],
            "sampleAnswer": (
                "After a windy shower in June, Mary discovered a weak young swift chick lying helplessly beside the old stone city wall. "
                "Worried about stray cats roaming the narrow lane, she placed it gently into a shoebox lined with soft tissues and air holes, and hurried straight to the city wildlife rescue center without feeding it bread or water. "
                "The kind veterinarian found no broken bones and cared carefully for the frightened bird for two full weeks. "
                "Before setting it free from the stone watchtower, staff added a tiny silver leg band to track its long migration. "
                "The following spring, while watching graceful swifts circle at golden sunset through binoculars, Mary happily spotted the same shining silver band soaring safely overhead."
            ),
        },
    },
    {
        "id": "bank-015",
        "title": "盲人无障碍电影院",
        "topic": "盲人无障碍电影院",
        "difficulty": "advanced",
        "difficulty_label": "进阶突破",
        "video_query": "cinema theater projector warm lights",
        "partA": {
            "text": (
                "Inside a quiet screening room on the third floor of the city library, lights dim gently every Sunday morning for a remarkable film session. "
                "Instead of relying purely on bright pictures, trained narrators sit beside soft microphones to weave vivid descriptions between spoken lines. "
                "They explain quiet glances, passing rainstorms, and shifting colors so visually impaired guests follow every subtle emotion effortlessly. "
                "Carefully paced scripts never talk over original music or actors' voices, preserving the genuine rhythm of cinema. "
                "After credits roll, audience members share tea and lively thoughts about favorite scenes, turning solitary listening into warm shared friendship."
            ),
            "highlightSentence": (
                "Carefully paced scripts never talk over original music or actors' voices, preserving the genuine rhythm of cinema."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是无障碍电影志愿解说员孙航。\n"
                "任务：(1) 与大学电影社社长 Eva 谈论盲人无障碍口述电影的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "audio description（口述影像）",
                "narrator（解说员）",
                "subtitle gap（台词间隙）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Sun Hang, I attended your Sunday screening and was moved by how naturally your voice fit between the dialogue."},
                {"speaker": "M", "text": "Thank you, Eva! Preparing a two-hour script actually takes nearly forty hours because we watch the film ten times to time every quiet gap down to the second."},
                {"speaker": "F", "text": "What is the hardest rule for new narrators to learn?"},
                {"speaker": "M", "text": "Describing what actually appears on screen without telling the audience how to feel. Instead of saying a room looks lonely, we mention one empty chair beneath a dim blue lamp."},
                {"speaker": "F", "text": "That quiet respect lets every listener build their own picture."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们怎样保证视障观众往返影院的安全？",
                    "keyPoints": ["safety", "visually impaired guests", "traveling"],
                    "references": [
                        "How do you ensure visually impaired guests travel safely to the screening?",
                        "What help do you provide for blind guests coming to the library?",
                    ],
                    "computerReplyTranscript": "Student guides wait beside Exit B of the nearest subway station forty minutes early. Each pair walks together carefully down a bright tactile path straight to the library elevator.",
                },
                {
                    "promptZh": "影院平时是怎么挑选播放影片的？",
                    "keyPoints": ["choose", "films", "screenings"],
                    "references": [
                        "How do you choose which films to play for the audience?",
                        "What kinds of movies are usually selected for Sunday screenings?",
                    ],
                    "computerReplyTranscript": "We collect requests inside our voice-message group every month and pick stories with clear soundtracks and rich human warmth. Classic comedies and gentle family dramas top the vote regularly.",
                },
                {
                    "promptZh": "如果想报名当志愿解说员，需要先培训吗？",
                    "keyPoints": ["training", "new volunteer narrators"],
                    "references": [
                        "Do new volunteer narrators need training before hosting a film?",
                        "How can a student train to become an audio narrator?",
                    ],
                    "computerReplyTranscript": "Yes, newcomers complete a three-week script workshop and carefully narrate two short five-minute film clips while blind audience advisors give honest, practical feedback on vocal clarity, tone, and pacing.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How long does it take to prepare a two-hour audio description script?",
                    "keyPoints": ["nearly forty hours"],
                    "references": ["Nearly forty hours.", "About forty hours."],
                },
                {
                    "questionEn": "What detail should narrators mention instead of saying a room looks lonely?",
                    "keyPoints": ["empty chair", "dim blue lamp"],
                    "references": ["One empty chair beneath a dim blue lamp.", "An empty chair under a blue lamp."],
                },
                {
                    "questionEn": "Where do student guides meet visually impaired guests before the film?",
                    "keyPoints": ["Exit B"],
                    "references": ["Beside Exit B of the nearest subway station.", "Exit B."],
                },
                {
                    "questionEn": "Which two film types regularly top the monthly audience vote?",
                    "keyPoints": ["classic comedies", "gentle family dramas"],
                    "references": ["Classic comedies and gentle family dramas.", "Comedies and family dramas."],
                },
                {
                    "questionEn": "Who gives feedback on clarity and pacing during the narrator workshop?",
                    "keyPoints": ["blind audience advisors"],
                    "references": ["Blind audience advisors.", "Blind advisors."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：汤姆首次口述电影因过多抒情打断原声而受挫，虚心请教视障大叔后学会克制白描并赢得热烈掌声。",
            "keywords": [
                {"en": "microphone", "zh": "麦克风"},
                {"en": "script", "zh": "讲稿"},
                {"en": "interruption", "zh": "打断"},
                {"en": "white cane", "zh": "盲杖"},
                {"en": "applause", "zh": "掌声"},
            ],
            "storyTranscript": (
                "Excited to try volunteer audio description for the library cinema, film student Tom spent an entire busy week writing poetic sentences about sunset colors and hopeful smiles. "
                "When Sunday morning arrived, he stepped up eagerly behind the dark microphone, eager to paint every tiny visual detail vividly for the silent screening hall. "
                "However, his enthusiasm made him read far too quickly, overlapping soft piano chords and even covering one key actor's whispered reply during a touching scene. "
                "After the bright lights flickered back on, Tom expected warm praise yet noticed an elderly regular tapping his white cane thoughtfully before asking to speak privately. "
                "Rather than complaining harshly, the blind listener gently explained that true movie magic lives inside the quiet spaces left open for imagination. "
                "Deeply humbled, Tom crossed out half his flowery adjectives and spent the next entire weekend timing every brief cue strictly inside natural silent pauses. "
                "When he narrated the following Sunday's train-station farewell using crisp, calm words—a dropped wool scarf, white steam curling past green station lamps—soft laughter and warm tears filled the rows, ending in heartfelt, grateful applause."
            ),
            "keyPoints": [
                "Tom volunteered to narrate a film at the library cinema for blind guests.",
                "He wrote overly poetic lines and spoke too quickly, covering music and actor dialogue.",
                "After the film, an elderly blind listener asked to speak with him privately.",
                "The man gently explained that listeners need space for imagination and natural sound.",
                "Humbled, Tom removed half his adjectives and timed cues inside silent gaps.",
                "On his next screening, he used calm, crisp descriptions of real actions.",
                "The audience was deeply moved and rewarded him with grateful applause.",
            ],
            "sampleAnswer": (
                "Film student Tom volunteered to narrate a Sunday movie for visually impaired guests at the quiet city library. "
                "Wanting to impress everyone, he packed his script with poetic feelings and spoke so fast that he accidentally covered soft piano music and an actor's quiet whispered line. "
                "Afterward, an elderly blind gentleman tapped his white cane and kindly told Tom that listeners prefer honest visual cues that leave quiet room for their own emotion. "
                "Taking the wise advice to heart, Tom cut half his flowery adjectives and practiced fitting brief lines smoothly into natural silent gaps. "
                "During the next screening, his calm, crisp descriptions brought every moving scene vividly to life, earning warm tears and heartfelt, grateful applause from the whole hall."
            ),
        },
    },
    {
        "id": "bank-016",
        "title": "冰川气象站高空观测",
        "topic": "冰川气象站高空观测",
        "difficulty": "challenge",
        "difficulty_label": "极限挑战",
        "video_query": "snow mountain glacier weather station",
        "partA": {
            "text": (
                "Perched atop a wind-carved ridge five thousand meters above sea level, an unmanned weather tower collects vital clues from retreating glaciers. "
                "Powered by rugged solar panels built to survive fierce frost, delicate sensors log air pressure, wind speed, and ice thickness every fifteen minutes. "
                "Twice each summer, small research teams hike along bright snowfields carrying calibrated probes to double-check automated satellite readings by hand. "
                "Thin oxygen makes every wrench turn slow and deliberate, demanding steady teamwork across steep slopes. "
                "Yet these uninterrupted mountain diaries help scientists predict downstream river flows accurately for millions of valley residents below."
            ),
            "highlightSentence": (
                "Yet these uninterrupted mountain diaries help scientists predict downstream river flows accurately for millions of valley residents below."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是冰川气象监测工程师陆川。\n"
                "任务：(1) 与科学播客主持人 Nora 谈论高海拔自动气象站维护的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "glacier（冰川）",
                "air pressure（气压）",
                "satellite（卫星）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Five thousand meters sounds harsh for electronics. How do you keep batteries alive through freezing winter blizzards?"},
                {"speaker": "M", "text": "We seal lithium packs inside insulated foam boxes buried half a meter beneath dry gravel, where temperatures stay roughly ten degrees warmer than the howling ridge."},
                {"speaker": "F", "text": "Do the stations upload live updates straight to your city laboratory?"},
                {"speaker": "M", "text": "Yes, a small dish sends compressed packets every six hours via satellite link, while a backup memory card stores three full years of raw readings."},
                {"speaker": "F", "text": "That double backup gives researchers complete peace of mind all winter."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们夏季上山检修必须遵守什么安全规则？",
                    "keyPoints": ["safety rules", "summer maintenance"],
                    "references": [
                        "What safety rules must the team follow during summer maintenance?",
                        "How do engineers stay safe while repairing the mountain tower?",
                    ],
                    "computerReplyTranscript": "Every climb begins before five in the morning so teams cross the glacier while surface ice stays solid. No one walks unroped across white snowfields, and everyone turns back if gusts exceed seventy kilometers.",
                },
                {
                    "promptZh": "冰层上积累的灰尘怎样影响融雪速度？",
                    "keyPoints": ["dust", "ice", "snow melt speed"],
                    "references": [
                        "How does dust on the glacier affect the speed of snow melting?",
                        "Why do scientists measure surface dust on the ice?",
                    ],
                    "computerReplyTranscript": "Dark mineral dust absorbs far more sunlight than clean white snow, accelerating summer melt sharply. Measuring dust thickness helps computer models explain why lower river peaks arrive earlier each decade.",
                },
                {
                    "promptZh": "这些气象数据会公开给高校研究人员使用吗？",
                    "keyPoints": ["weather data", "open", "university researchers"],
                    "references": [
                        "Is this weather data shared openly with university researchers?",
                        "Can college scientists access your glacier station readings?",
                    ],
                    "computerReplyTranscript": "Yes, cleaned monthly summaries are uploaded to our open climate archive for universities worldwide. Students studying hydrology can freely download ten-year rainfall and wind trends without paying any fee.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "Where are the insulated battery boxes buried to stay warmer?",
                    "keyPoints": ["beneath dry gravel"],
                    "references": ["Half a meter beneath dry gravel.", "Under dry gravel."],
                },
                {
                    "questionEn": "How often does the station send compressed packets via satellite?",
                    "keyPoints": ["every six hours"],
                    "references": ["Every six hours.", "Once every six hours."],
                },
                {
                    "questionEn": "Before what time does every maintenance climb begin?",
                    "keyPoints": ["before five in the morning"],
                    "references": ["Before five in the morning.", "Before 5 a.m."],
                },
                {
                    "questionEn": "What happens when dark dust settles on clean white glacier snow?",
                    "keyPoints": ["absorbs more sunlight", "accelerates melt"],
                    "references": ["It absorbs more sunlight and accelerates melting.", "It speeds up summer melting."],
                },
                {
                    "questionEn": "How many years of rainfall trends can students download free?",
                    "keyPoints": ["ten-year"],
                    "references": ["Ten-year rainfall trends.", "Ten years."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：玛丽高原检修时遇暴风雪丢失备份卡，冷静按安全规程下撤并于放晴晨重登成功带回数据。",
            "keywords": [
                {"en": "wind sensor", "zh": "风速仪"},
                {"en": "memory card", "zh": "存储卡"},
                {"en": "snow squall", "zh": "暴雪"},
                {"en": "base tent", "zh": "大本营帐篷"},
                {"en": "glacier diary", "zh": "冰川记录"},
            ],
            "storyTranscript": (
                "High along a gleaming ice ridge, young climatologist Mary worked carefully beside her experienced teammate to replace a cracked wind sensor before noon. "
                "The bright morning sky suddenly darkened behind rising silver clouds, turning gentle mountain gusts into a biting snow squall within ten short minutes. "
                "Through thick wool gloves, Mary slowly unscrewed the tiny steel latch and pulled out the backup memory card holding an entire cold winter of rare scientific measurements. "
                "Just as she turned toward her waterproof pouch, a fierce blast ripped the lid open and blew the small black card across fresh drifting powder. "
                "Refusing to rush blindly near hidden ice cracks, Mary calmly marked the exact spot with two bright orange flags and followed strict safety rules straight back down to the base tent. "
                "That sleepless night, wind roared furiously across the nylon walls while her team warmed ginger soup and waited patiently inside. "
                "At dawn, sparkling calm returned. Returning directly beside their orange markers, Mary swept the powdery snow drift slowly with a flat plastic ruler and recovered the priceless glacier diary completely intact, grinning proudly beneath blue sky."
            ),
            "keyPoints": [
                "Mary climbed an ice ridge to replace a cracked wind sensor.",
                "A sudden snow squall turned calm winds fierce within ten minutes.",
                "While transferring the winter backup memory card, a gust blew it into the snow.",
                "Rather than rushing near hidden ice cracks, she marked the spot with orange flags.",
                "Following safety rules, the team descended safely to the base tent overnight.",
                "The next calm morning, they returned directly to the orange markers.",
                "Mary swept the powder gently with a plastic ruler and recovered the card intact.",
            ],
            "sampleAnswer": (
                "While young scientist Mary worked with her experienced partner to replace a damaged wind sensor on a high ice ridge, a sudden snow squall swept in quickly. "
                "As she pulled out the valuable winter memory card, a fierce gust blew it straight into the fresh drifting powder. "
                "Instead of panicking near dangerous hidden ice cracks, Mary carefully planted two bright orange flags to mark the spot and climbed safely down to the base tent overnight. "
                "After waiting out the roaring storm patiently until calm dawn sunlight returned, the pair hiked straight back to the orange markers in bright air. "
                "Sweeping the soft snow gently beside the flags with a flat plastic ruler, Mary recovered the priceless memory card completely unharmed."
            ),
        },
    },
    {
        "id": "bank-017",
        "title": "校园雨水花园建设",
        "topic": "校园雨水花园建设",
        "difficulty": "basic",
        "difficulty_label": "基础入门",
        "video_query": "rain garden plants pond pathway",
        "partA": {
            "text": (
                "Outside the west gate of our middle school, a muddy corner used to flood after every summer shower. "
                "Last spring, geography teachers and student volunteers reshaped the low ground into a lively rain garden. "
                "Curved gravel channels guide rushing roof water smoothly down toward layered sand, river pebbles, and thirsty native ferns. "
                "Within half an hour after rain stops, puddles disappear naturally without blocking the brick sidewalk. "
                "Colorful dragonflies and small frogs soon discovered the shallow stone pool, turning a dull corner into an open biology classroom. "
                "Simple smart design turns messy storms into helpful resources."
            ),
            "highlightSentence": (
                "Within half an hour after rain stops, puddles disappear naturally without blocking the brick sidewalk."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是校园雨水花园小导游王可。\n"
                "任务：(1) 与兄弟学校来访同学 Sam 谈论校园雨水花园改造的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "rain garden（雨水花园）",
                "gravel（砾石）",
                "native fern（本土蕨类）",
            ],
            "dialogue": [
                {"speaker": "M", "text": "Hey Sam, welcome to our rain garden! Before last spring, this sidewalk stayed flooded every rainy morning."},
                {"speaker": "F", "text": "It looks so green now! What materials sit underneath these smooth river stones?"},
                {"speaker": "M", "text": "Three neat layers: thick gravel on top, washed sand in the middle, and loose garden soil below to filter leaves and soak up storm water."},
                {"speaker": "F", "text": "How long did it take students to plant all the flowers and ferns?"},
                {"speaker": "M", "text": "Just two sunny weekends. Nearly forty volunteers worked together with wooden shovels."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们在干旱的冬天怎么给花园浇水？",
                    "keyPoints": ["water", "garden", "dry winter"],
                    "references": [
                        "How do you water the garden during dry winter months?",
                        "What keeps the plants alive when it rarely rains in winter?",
                    ],
                    "computerReplyTranscript": "We planted hardy native grasses that need very little extra water once roots grow deep. During long dry weeks, caretakers open a blue rainwater tank connected to the bike-shed roof.",
                },
                {
                    "promptZh": "雨水花园平时需要学生怎么维护？",
                    "keyPoints": ["maintain", "rain garden"],
                    "references": [
                        "How do students maintain the rain garden each week?",
                        "What simple maintenance does the garden require?",
                    ],
                    "computerReplyTranscript": "Every Wednesday after class, two students sweep fallen leaves out of the stone drain so water flows smoothly. They also carefully write down the pond depth inside our classroom weather notebook.",
                },
                {
                    "promptZh": "这座花园对学校附近的生物有什么帮助？",
                    "keyPoints": ["help", "wildlife", "creatures", "around school"],
                    "references": [
                        "How does this garden help small creatures near the school?",
                        "What animals have returned since the rain garden opened?",
                    ],
                    "computerReplyTranscript": "Dragonflies, colorful butterflies, and tiny tree frogs now gather beside the damp stones after school. Students sketch them calmly during spring art lessons instead of disturbing their quiet resting places.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "What sits in the middle layer underneath the smooth river stones?",
                    "keyPoints": ["washed sand"],
                    "references": ["Washed sand.", "A layer of washed sand."],
                },
                {
                    "questionEn": "How many volunteers helped plant the flowers and ferns?",
                    "keyPoints": ["nearly forty"],
                    "references": ["Nearly forty volunteers.", "About forty."],
                },
                {
                    "questionEn": "Where is the blue rainwater tank connected?",
                    "keyPoints": ["bike-shed roof"],
                    "references": ["To the bike-shed roof.", "The bike-shed roof."],
                },
                {
                    "questionEn": "On which day do students sweep fallen leaves out of the drain?",
                    "keyPoints": ["every Wednesday"],
                    "references": ["Every Wednesday after class.", "Wednesday."],
                },
                {
                    "questionEn": "What do students do beside the stones during spring art lessons?",
                    "keyPoints": ["sketch them"],
                    "references": ["They sketch the small creatures calmly.", "Sketch dragonflies, butterflies, and frogs."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：汤姆见雨后校门积水难行，与伙伴画图测量并说服校长建起小巧高效的校园雨水花园。",
            "keywords": [
                {"en": "puddle", "zh": "水坑"},
                {"en": "chalk map", "zh": "粉笔草图"},
                {"en": "headmaster", "zh": "校长"},
                {"en": "river stones", "zh": "鹅卵石"},
                {"en": "dragonfly", "zh": "蜻蜓"},
            ],
            "storyTranscript": (
                "One damp Monday in March, Tom slipped slightly while dodging a huge muddy puddle right outside his middle school's west gate. "
                "Looking back at soaked sneakers lining the warm hallway, he wondered why rainwater gathered beside the brick sidewalk after every single spring storm. "
                "That afternoon, Tom teamed up with two classmates from the geography club to trace how water flowed rapidly down the sloped bike-shed roof. "
                "Using colored chalk and a long tape measure, they drew a clear chalk map proposing a shallow planted basin layered with clean sand and smooth river stones. "
                "Nervously, the three students carried their neat folder straight to the headmaster's office right after lunch. "
                "Impressed by their careful numbers and tiny budget, the headmaster immediately approved buying smooth river pebbles and hardy local ferns. "
                "Two sunny weekends later, laughing classes dug the curved channel and pressed every green root firmly into damp garden soil. "
                "When the next heavy May shower poured down, students rushed eagerly to the window smiling widely. "
                "Instead of forming a wide puddle, water glided softly into the glowing garden, welcoming a bright blue dragonfly by morning."
            ),
            "keyPoints": [
                "Tom slipped near a muddy puddle outside the school's west gate.",
                "He and two geography club friends studied how rain flowed from the bike-shed roof.",
                "They created a chalk map proposing a basin layered with sand and river stones.",
                "They nervously presented their neat plan and small budget to the headmaster.",
                "The headmaster approved buying pebbles and native ferns right away.",
                "Over two weekends, students dug the channel and planted the ferns.",
                "During the next heavy rain, water drained cleanly into the garden.",
                "A bright blue dragonfly visited the new garden the next morning.",
            ],
            "sampleAnswer": (
                "After slipping near a huge muddy puddle outside his school's west gate, Tom wondered how to stop the brick sidewalk from flooding after every storm. "
                "He joined two classmates from the geography club to measure water flow from the sloped bike-shed roof and drew a clear chalk plan for a shallow rain garden filled with clean sand and river stones. "
                "Though nervous, they shared their neat budget with the headmaster, who happily approved buying smooth pebbles and hardy native ferns right away. "
                "Over two sunny weekends, laughing volunteers dug curved channels and planted the green garden. "
                "When heavy rain fell in May, the water vanished cleanly into the basin, and a bright blue dragonfly arrived to visit the next morning."
            ),
        },
    },
    {
        "id": "bank-018",
        "title": "渔港灯塔百年守护",
        "topic": "渔港灯塔百年守护",
        "difficulty": "standard",
        "difficulty_label": "标准实战",
        "video_query": "coastal lighthouse ocean harbor sunset",
        "partA": {
            "text": (
                "Standing straight atop a dark granite cliff, a white coastal lighthouse has guided fishing boats safely into harbor for nearly one hundred years. "
                "Thick curved glass rings gather light from one steady lamp and send soft silver beams far across foggy winter waves. "
                "Modern ships rely daily on digital satellite charts, yet local captains still trust the rhythmic flash whenever power fails at sea. "
                "Retired keepers volunteer inside the small round room downstairs to polish brass railings and share old storm logbooks. "
                "When evening settles pink across the tide, families stroll upward to watch the faithful beacon awaken above the water."
            ),
            "highlightSentence": (
                "Modern ships rely daily on digital satellite charts, yet local captains still trust the rhythmic flash whenever power fails at sea."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是渔港灯塔文史志愿者周海。\n"
                "任务：(1) 与旅行记者 Mia 谈论百年渔港灯塔保护的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "lighthouse（灯塔）",
                "logbook（航海日志）",
                "beacon（灯标）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "The spiral staircase feels steep yet spotless! When was this white lighthouse first lit above the harbor?"},
                {"speaker": "M", "text": "It shone for the very first time in November 1927. Back then, keepers carried heavy cans of lamp oil up ninety-two stone steps every dusk."},
                {"speaker": "F", "text": "Does anyone still climb up to turn the lamp on each evening?"},
                {"speaker": "M", "text": "An automatic light sensor switches it on at sunset now, though two retired keepers inspect the backup battery every Tuesday morning."},
                {"speaker": "F", "text": "It is wonderful that local families still guard this harbor landmark."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "你们在灯塔一楼展示了哪些珍贵旧物？",
                    "keyPoints": ["old items", "displayed", "ground floor"],
                    "references": [
                        "What old items are displayed on the ground floor of the lighthouse?",
                        "What historical objects can visitors see downstairs?",
                    ],
                    "computerReplyTranscript": "Visitors love reading handwritten storm logbooks from the 1960s beside a shiny brass foghorn and faded hand-drawn harbor maps. Every page records wind direction, tide height, and returning boat counts.",
                },
                {
                    "promptZh": "游客可以爬上塔顶平台看日落吗？",
                    "keyPoints": ["visitors", "climb", "top platform", "sunset"],
                    "references": [
                        "Can visitors climb up to the top platform to watch the sunset?",
                        "Are tourists allowed onto the top deck in the evening?",
                    ],
                    "computerReplyTranscript": "We open the upper balcony only in calm weather for groups of ten guests before five o'clock. During strong sea winds, everyone enjoys the view safely from the grass cliff path below.",
                },
                {
                    "promptZh": "海岸盐雾会不会很快腐蚀灯塔墙面？",
                    "keyPoints": ["salty sea air", "damage", "lighthouse walls"],
                    "references": [
                        "Does salty sea air damage the white lighthouse walls quickly?",
                        "How do you protect the stone tower from coastal salt spray?",
                    ],
                    "computerReplyTranscript": "It definitely wears paint down fast, so community painters apply fresh waterproof white lime every two autumns. That traditional coat lets stone walls breathe instead of trapping damp salt inside.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "In what year was the lighthouse first lit?",
                    "keyPoints": ["1927"],
                    "references": ["1927.", "November 1927."],
                },
                {
                    "questionEn": "How many stone steps lead up inside the lighthouse?",
                    "keyPoints": ["ninety-two"],
                    "references": ["Ninety-two stone steps.", "Ninety-two."],
                },
                {
                    "questionEn": "Which decade are the displayed storm logbooks from?",
                    "keyPoints": ["1960s"],
                    "references": ["The 1960s.", "From the 1960s."],
                },
                {
                    "questionEn": "How many guests are allowed onto the upper balcony in calm weather?",
                    "keyPoints": ["ten guests"],
                    "references": ["Groups of ten guests.", "Ten."],
                },
                {
                    "questionEn": "How often do painters apply fresh waterproof white lime?",
                    "keyPoints": ["every two autumns"],
                    "references": ["Every two autumns.", "Once every two years."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：海雾停电之夜老灯塔备用电源故障，玛丽随退休守塔爷爷提手电上塔接通电路护航渔船归港。",
            "keywords": [
                {"en": "sea fog", "zh": "海雾"},
                {"en": "power cut", "zh": "停电"},
                {"en": "lantern", "zh": "手提灯"},
                {"en": "loose wire", "zh": "松动电线"},
                {"en": "harbor", "zh": "渔港"},
            ],
            "storyTranscript": (
                "During summer break, Mary stayed at her grandfather's cozy coastal cottage just below the century-old white lighthouse he had guarded faithfully for thirty long years. "
                "One humid Friday evening, thick silver sea fog rolled silently across the wide harbor while a sudden power cut plunged every quiet hillside street into deep darkness. "
                "Worried about three small wooden fishing boats still returning past sharp hidden rocks, Mary looked upward and gasped—the steady white beam had stopped turning completely. "
                "Grabbing a heavy battery lantern, her calm grandfather waved Mary along as they hurried swiftly up all ninety-two stone steps in steady rhythm. "
                "Inside the damp switch room, Mary aimed her bright beam cleanly across the dusty metal fuse panel while her sharp-eyed grandfather spotted a loose wire shaken free by strong sea winds. "
                "Working steadily together, he tightened the brass screw securely and flipped the heavy backup switch. "
                "With a soft click, reassuring silver light swept safely across the foggy waves once again. "
                "Half an hour later, joyful horn blasts echoed warmly up from the calm harbor below as every tired fishing boat glided home unharmed."
            ),
            "keyPoints": [
                "Mary stayed near the old lighthouse where her grandfather had worked for thirty years.",
                "One foggy evening, a sudden power cut stopped the lighthouse beam.",
                "Three small fishing boats were still heading home past hidden rocks.",
                "Her grandfather grabbed a lantern and hurried up the ninety-two steps with Mary.",
                "Mary held the light steady while her grandfather found a loose wire.",
                "He tightened the screw and switched on the backup power safely.",
                "The bright beam returned and guided all three fishing boats safely into the harbor.",
            ],
            "sampleAnswer": (
                "One foggy summer evening while Mary stayed with her retired lighthouse-keeper grandfather, a sudden power cut shut down the quiet village lights and stopped the old coastal beacon. "
                "Knowing three small wooden fishing boats were still sailing home past dangerous hidden rocks, her calm grandfather grabbed a heavy battery lantern and led Mary straight up all ninety-two stone steps. "
                "Inside the damp switch room, Mary held the bright light steadily as her sharp-eyed grandfather spotted a loose wire, tightened the brass screw securely, and flipped on the heavy backup switch. "
                "The steady silver beam shone brightly across the foggy waves once more. "
                "Soon, grateful boat horns echoed happily from the calm harbor below as every fisherman glided safely home."
            ),
        },
    },
    {
        "id": "bank-019",
        "title": "旧铁轨高架空中公园",
        "topic": "旧铁轨高架空中公园",
        "difficulty": "advanced",
        "difficulty_label": "进阶突破",
        "video_query": "urban green park pedestrian bridge trees",
        "partA": {
            "text": (
                "Rising quietly above busy brick avenues, an abandoned elevated freight railway now blossoms as a kilometer-long sky park. "
                "Rather than tearing the rusted steel bridge down at huge expense, city planners preserved sturdy tracks alongside wooden benches and native wildflowers. "
                "Morning runners cross smoothly past hanging vines without stopping for traffic signals, while retired neighbors pause beneath leafy arches to chat. "
                "Tiny bronze plaques embedded between steel rails recall factory whistles and timber carts that once linked the old riverfront. "
                "Creative reuse turns industrial memory into breathing room, offering crowded districts shade, fresh air, and gentle sunset walks."
            ),
            "highlightSentence": (
                "Creative reuse turns industrial memory into breathing room, offering crowded districts shade, fresh air, and gentle sunset walks."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是城市高架公园景观设计师陈默。\n"
                "任务：(1) 与外国建筑学者 Lucas 谈论旧铁轨改建空中公园的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "elevated railway（高架铁轨）",
                "industrial memory（工业记忆）",
                "bronze plaque（铜制铭牌）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "I love how rusty rail tracks still peek gracefully through the wild grass! Was keeping them structurally difficult?"},
                {"speaker": "M", "text": "Actually, strengthening the original iron beams cost forty percent less than demolishing the entire bridge and hauling concrete away."},
                {"speaker": "F", "text": "How do you stop heavy tree roots from cracking the shallow concrete deck?"},
                {"speaker": "M", "text": "We avoided deep forest trees entirely, choosing shallow-rooted shrubs, climbing vines, and ornamental grasses set inside raised steel planters."},
                {"speaker": "F", "text": "That keeps the garden thriving while protecting the century-old steel structure."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "高架公园怎样方便轮椅和婴儿车通行？",
                    "keyPoints": ["wheelchairs", "strollers", "access", "sky park"],
                    "references": [
                        "How does the sky park make access easy for wheelchairs and strollers?",
                        "What facilities help disabled guests and parents reach the elevated path?",
                    ],
                    "computerReplyTranscript": "Two slow glass elevators stand at opposite ends of the bridge, and a wide sloping ramp links directly into the neighborhood library plaza. Every walkway surface uses non-slip timber slats.",
                },
                {
                    "promptZh": "夜晚亮灯时怎样避免打扰周围居民？",
                    "keyPoints": ["evening lights", "avoid disturbing", "neighbors"],
                    "references": [
                        "How do the evening lights avoid disturbing nearby residents?",
                        "What lighting design protects neighbors' sleep at night?",
                    ],
                    "computerReplyTranscript": "All lamps hide inside low knee-high railing tubes angled strictly downward onto the wooden path. After ten thirty, warm brightness automatically dims by half so nearby apartment windows stay peaceful.",
                },
                {
                    "promptZh": "你们怎么收集周围老居民的铁轨故事？",
                    "keyPoints": ["collect stories", "old railway", "residents"],
                    "references": [
                        "How did you collect local residents' stories about the old railway?",
                        "Where do the memories on those bronze plaques come from?",
                    ],
                    "computerReplyTranscript": "Students from two nearby high schools recorded forty audio interviews inside corner teahouses last spring. Scanning the tiny codes beside each bronze plaque lets walkers hear those original local voices.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "How much less did strengthening the bridge cost compared to demolishing it?",
                    "keyPoints": ["forty percent less"],
                    "references": ["Forty percent less.", "40% less."],
                },
                {
                    "questionEn": "What did designers use to hold shrubs and grasses above the deck?",
                    "keyPoints": ["raised steel planters"],
                    "references": ["Raised steel planters.", "Steel planters."],
                },
                {
                    "questionEn": "Where does the wide sloping ramp connect directly?",
                    "keyPoints": ["neighborhood library plaza"],
                    "references": ["Into the neighborhood library plaza.", "The library plaza."],
                },
                {
                    "questionEn": "At what time does the path lighting automatically dim by half?",
                    "keyPoints": ["after ten thirty"],
                    "references": ["After ten thirty at night.", "10:30 p.m."],
                },
                {
                    "questionEn": "How many audio interviews did local high school students record?",
                    "keyPoints": ["forty"],
                    "references": ["Forty audio interviews.", "Forty."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：老火车司机爷爷以为废弃铁桥将被拆除而失落，汤姆带他走上改建后的空中公园重听当年汽笛故事。",
            "keywords": [
                {"en": "steel bridge", "zh": "钢桥"},
                {"en": "wooden bench", "zh": "木长椅"},
                {"en": "bronze plaque", "zh": "铜铭牌"},
                {"en": "old whistle", "zh": "旧汽笛"},
                {"en": "sunset", "zh": "日落"},
            ],
            "storyTranscript": (
                "Ever since the city closed its old freight line, retired driver Grandfather Zhou carefully avoided passing near the quiet steel bridge where he had guided morning trains for forty hardworking winters. "
                "He believed engineers would surely crush the rusted iron rails into scrap metal and erase every cherished trace of his proud youth. "
                "Knowing how deeply he missed the place, his grandson Tom kept a cheerful surprise secret until opening Saturday. "
                "That warm sunny afternoon, Tom guided his grandfather politely up a gleaming glass elevator—stepping straight out onto a blooming elevated sky park. "
                "Grandfather Zhou paused wide-eyed along the smooth timber boardwalk as bright wildflowers swayed gently between the original iron tracks. "
                "Tom led him calmly to a sunny wooden bench beside a gleaming bronze plaque etched neatly with a tiny train sketch. "
                "Scanning the small digital code softly on his phone, Tom played a clear warm recording of the old station bell and an elderly engineer's cheerful laughter. "
                "Recognizing his own mentor's familiar story echoing beside laughing local children, Grandfather Zhou smiled warmly as golden sunset painted the long green bridge bright amber."
            ),
            "keyPoints": [
                "Grandfather Zhou avoided the closed steel bridge where he had driven freight trains.",
                "He felt sad thinking the rusted rails would be torn down and forgotten.",
                "His grandson Tom kept the new sky park opening a surprise until Saturday.",
                "Tom took him up a glass elevator onto the green elevated park.",
                "Grandfather Zhou was amazed to see wildflowers growing beside the original tracks.",
                "They sat on a wooden bench next to a bronze plaque with a train sketch.",
                "Tom scanned a code to play an old recording of the station bell and stories.",
                "Grandfather Zhou felt deeply comforted seeing his memories alive among children.",
            ],
            "sampleAnswer": (
                "After the city's old freight railway closed, retired driver Grandfather Zhou felt deeply sad and avoided the quiet steel bridge, fearing the rusted tracks would be torn down and forgotten. "
                "Wanting to cheer him up, his grandson Tom kept a wonderful surprise until opening Saturday and rode a glass elevator with him straight onto the new elevated sky park. "
                "Grandfather Zhou paused amazed as he saw colorful wildflowers blooming beside the original iron rails. "
                "Tom led him gently to a sunny wooden bench near a gleaming bronze plaque etched with a small train sketch. "
                "When Tom scanned the code to play a warm recording of the old station bell and familiar stories, Grandfather Zhou smiled warmly in the golden sunset."
            ),
        },
    },
    {
        "id": "bank-020",
        "title": "青铜器三维数字建档",
        "topic": "青铜器三维数字建档",
        "difficulty": "challenge",
        "difficulty_label": "极限挑战",
        "video_query": "museum sculpture gallery lighting artifact",
        "partA": {
            "text": (
                "After public galleries lock each evening, museum engineers set up slender optical scanners beside ancient bronze vessels resting inside velvet cases. "
                "Harmless bands of cool structured light glide silently across dragon carvings, capturing millions of surface points down to a tenth of a millimeter. "
                "Unlike plaster molds that once risked pulling fragile green rust away, contactless scanning leaves historic metal completely untouched. "
                "Software then stitches every angle into sharp interactive models that schoolteachers spin freely on classroom screens far from the capital. "
                "By uniting patient archaeology with light-based precision, fragile treasures endure both physically and digitally for curious minds ahead."
            ),
            "highlightSentence": (
                "Unlike plaster molds that once risked pulling fragile green rust away, contactless scanning leaves historic metal completely untouched."
            ),
        },
        "partB": {
            "scenarioZh": (
                "角色：你是博物馆数字化工程师沈哲。\n"
                "任务：(1) 与海外策展人 Emily 探讨青铜器三维数字建档的话题；\n"
                "(2) 根据谈话内容回答另一朋友的提问。"
            ),
            "vocabLabel": "参考词汇",
            "vocabHints": [
                "structured light（结构光）",
                "bronze vessel（青铜器）",
                "contactless（无接触的）",
            ],
            "dialogue": [
                {"speaker": "F", "text": "Your digital scans show tiny tool marks invisible to the naked eye. Why do teams work strictly after gallery closing hours?"},
                {"speaker": "M", "text": "Even gentle footsteps vibrate wooden floors enough to blur high-precision point clouds. Working after nine o'clock keeps stray light and floor vibration near zero."},
                {"speaker": "F", "text": "Does bright optical scanning heat up the delicate bronze surface?"},
                {"speaker": "M", "text": "Not at all. We use low-energy blue LED patterns that raise surface temperature by less than half a degree, far safer than traditional flash lamps."},
                {"speaker": "F", "text": "That quiet evening work protects both ancient metal and sharp scan accuracy."},
            ],
            "threeQuestions": [
                {
                    "promptZh": "光滑反光的青铜表面怎么防止扫描失真？",
                    "keyPoints": ["shiny metal", "prevent distortion", "scanning"],
                    "references": [
                        "How do you prevent shiny metal surfaces from distorting the scan?",
                        "What method helps scan reflective bronze without blinding glare?",
                    ],
                    "computerReplyTranscript": "We cross-polarize the camera lenses using thin glass filters instead of spraying dull white powder on the artifact. That preserves natural green patina cleanly while removing distracting reflections.",
                },
                {
                    "promptZh": "完成一件大型青铜鼎建档大概需要多长时间？",
                    "keyPoints": ["how long", "archive", "large bronze tripod"],
                    "references": [
                        "How long does it take to digitally archive one large bronze tripod?",
                        "How many hours are needed to scan and stitch a large bronze vessel?",
                    ],
                    "computerReplyTranscript": "Scanning takes two quiet nights to capture every hidden groove beneath the heavy handles. Cleaning stray points and matching true museum color requires another five full days in the lab.",
                },
                {
                    "promptZh": "乡村中学老师可以免费下载这些三维模型吗？",
                    "keyPoints": ["rural teachers", "download", "3D models", "free"],
                    "references": [
                        "Can rural school teachers download these 3D models for free?",
                        "Are the completed digital bronze models freely available to schools?",
                    ],
                    "computerReplyTranscript": "Yes, lightweight classroom versions sit inside our public education portal alongside printable lesson guides. Students can rotate ancient inscriptions smoothly even on older school library tablets without lag.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionEn": "Why do engineers strictly avoid daytime footsteps during scanning?",
                    "keyPoints": ["vibrate wooden floors", "blur point clouds"],
                    "references": ["Footsteps vibrate wooden floors and blur point clouds.", "They cause floor vibrations that blur scans."],
                },
                {
                    "questionEn": "By how much do the blue LED patterns raise bronze temperature?",
                    "keyPoints": ["less than half a degree"],
                    "references": ["Less than half a degree.", "Under 0.5 degrees."],
                },
                {
                    "questionEn": "What optical accessory replaces spraying dull powder on shiny bronze?",
                    "keyPoints": ["thin glass filters"],
                    "references": ["Thin cross-polarized glass filters.", "Glass lens filters."],
                },
                {
                    "questionEn": "How many days in the lab are needed to clean points and match color?",
                    "keyPoints": ["five full days"],
                    "references": ["Five full days.", "Five days."],
                },
                {
                    "questionEn": "What comes alongside lightweight 3D models inside the education portal?",
                    "keyPoints": ["printable lesson guides"],
                    "references": ["Printable lesson guides.", "Lesson guides."],
                },
            ],
        },
        "partC": {
            "storyHintZh": "梗概：实习生玛丽深夜扫描青铜爵发现底座反光缺面，坚持调角度重扫竟意外发现隐藏古文字。",
            "keywords": [
                {"en": "night gallery", "zh": "深夜展厅"},
                {"en": "glare", "zh": "反光"},
                {"en": "missing patch", "zh": "缺失面"},
                {"en": "polarized filter", "zh": "偏振滤镜"},
                {"en": "ancient mark", "zh": "古铭文"},
            ],
            "storyTranscript": (
                "Late one Friday evening, graduate intern Mary stayed inside the hushed night gallery helping her supervisor build a detailed three-dimensional archive of a delicate bronze cup from the Shang dynasty. "
                "When she checked the stitched computer model near midnight, every smooth curve shone sharply except one small shadowed base section warped by stubborn mirror-like glare. "
                "Tired and ready to head home, a hurried helper suggested filling the missing patch smoothly using digital guess lines since very few museum visitors ever peered beneath the narrow bronze foot. "
                "Mary paused thoughtfully and shook her head, remembering her mentor's strict golden rule never to invent what history did not truly show. "
                "Calming her quiet frustration, she carefully adjusted the thin polarized glass filter, lowered the heavy steel tripod steadily by twenty centimeters, and captured twelve extra angled frames before dawn. "
                "When morning software revealed the crystal-clear curve across her monitor, both scholars leaned forward eagerly in sudden silence. "
                "Hidden smoothly beneath centuries of pale green rust sat a crisp ancient mark naming the proud family workshop—a rare tiny discovery that richly rewarded Mary's honest, careful, patient work."
            ),
            "keyPoints": [
                "Mary worked late in the gallery to make a 3D scan of a Shang dynasty bronze cup.",
                "Near midnight, she found a small missing patch on the base caused by glare.",
                "A tired helper suggested filling the gap with guessed digital lines.",
                "Mary refused because history must never be invented digitally.",
                "She adjusted the polarized filter, lowered the tripod, and rescanned twelve frames.",
                "By morning, the stitched model showed the base clearly without distortion.",
                "They unexpectedly discovered a crisp ancient workshop mark beneath the green rust.",
            ],
            "sampleAnswer": (
                "One Friday night, graduate intern Mary helped scan a delicate Shang dynasty bronze cup inside the quiet museum gallery. "
                "Checking the stitched computer model near midnight, she spotted a small missing patch on the shadowed base caused by stubborn glare. "
                "A tired teammate suggested smoothing it over with guessed digital lines since very few visitors ever look underneath, yet Mary firmly refused to fake historic details. "
                "Instead, she carefully adjusted the thin polarized glass filter, lowered the heavy steel tripod twenty centimeters, and captured twelve new angled scans before dawn. "
                "When morning software completed the crisp curved base, both researchers gasped in delight: hidden beneath pale green rust appeared a tiny ancient mark identifying the original family workshop."
            ),
        },
    },
]
