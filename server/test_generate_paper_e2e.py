#!/usr/bin/env python3
"""End-to-end self-test for AI paper generation, PaperJobStore, and server routes."""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import ai_paper_generator as apg  # noqa: E402
import validate_pack  # noqa: E402
from server import paper_job_store  # noqa: E402


PART_A_TEXT = (
    "Every morning along the quiet coast, gentle waves wash across smooth stones and golden sand. "
    "Sunlight slowly rises above the distant hills, turning the calm sea into a mirror of silver and blue. "
    "Seabirds circle over the harbor while fishermen check their wooden boats and repair woven nets together. "
    "Along the winding path, volunteers pick up plastic bottles to protect local marine habitats. "
    "Children watch small crabs hide beside cool tide pools and learn how delicate coastal life truly is. "
    "When people care for the shore with steady daily actions, clean water and vibrant wildlife return for every future season."
)

PART_C_TEXT = (
    "Last Saturday morning, Tom joined a community tree planting project near the town river. "
    "When he arrived at the park gate, the sky was cloudy and a cool wind blew across the grass. "
    "Many students stood together beside rows of young trees, shovels, and bright blue watering cans. "
    "Tom felt slightly worried because he had never planted a tree before in his life. "
    "Soon a friendly volunteer showed him how to dig a deep hole and place each sapling gently inside. "
    "Tom worked carefully with his classmate Mary, covering the roots with soft soil and pressing it firmly down. "
    "Halfway through the morning, light rain began to fall, making their shoes muddy and heavy. "
    "Instead of giving up, they laughed, shared umbrellas, and carried extra water buckets along the muddy riverbank. "
    "By noon, the clouds parted and warm sunlight shone over forty newly planted trees waving in the breeze. "
    "Everyone felt proud of their teamwork and promised to visit the river every month to watch the forest grow. "
    "Before heading home, Tom took a photograph of his favorite sapling and smiled brightly at the peaceful green park."
)


def _build_valid_llm_payload(paper_id: str) -> str:
    manifest = {
        "schemaVersion": 1,
        "id": paper_id,
        "title": "AI 模拟卷 · 海岸保护",
        "description": "E2E self-test fixture",
        "partA": {
            "title": "Part A Reading Aloud（模仿朗读）",
            "fullScore": 20,
            "modelAudio": "audio/partA.mp3",
            "text": PART_A_TEXT,
            "highlightSentence": (
                "Sunlight slowly rises above the distant hills, turning the calm sea into a mirror of silver and blue."
            ),
            "speakerHint": "British English",
            "prepareSec": 60,
            "recordSec": 58,
        },
        "partB": {
            "title": "Part B Role Play（角色扮演）",
            "fullScore": 16,
            "scenarioZh": "角色：你是Mary。\n任务：(1) 与朋友Tom谈论海岸保护活动；(2) 根据谈话内容回答另一朋友的提问。",
            "vocabHints": ["coast（海岸）", "volunteer（志愿者）"],
            "dialogueAudio": "audio/partB_dialogue.mp3",
            "dialogueTranscript": (
                "M: Hi Mary, I joined a beach cleanup team last weekend.\n"
                "W: That sounds meaningful. Where did you go?"
            ),
            "threeQuestions": [
                {
                    "promptZh": "你们上周末去了哪里开展活动？",
                    "prepareSec": 20,
                    "recordSec": 10,
                    "keyPoints": ["where", "go"],
                    "references": ["Where did you go last weekend?"],
                    "computerReplyAudio": "audio/partB_reply1.mp3",
                    "computerReplyTranscript": "We went to the eastern beach early in the morning.",
                },
                {
                    "promptZh": "一共有多少志愿者参加了？",
                    "prepareSec": 20,
                    "recordSec": 10,
                    "keyPoints": ["how many", "volunteers"],
                    "references": ["How many volunteers joined the activity?"],
                    "computerReplyAudio": "audio/partB_reply2.mp3",
                    "computerReplyTranscript": "About thirty students and teachers joined us there.",
                },
                {
                    "promptZh": "这次活动给你带来了什么收获？",
                    "prepareSec": 20,
                    "recordSec": 10,
                    "keyPoints": ["what", "learn"],
                    "references": ["What did you learn from this experience?"],
                    "computerReplyAudio": "audio/partB_reply3.mp3",
                    "computerReplyTranscript": "I learned that small habits keep the ocean clean.",
                },
            ],
            "fiveAnswers": [
                {
                    "questionAudio": "audio/partB_q1.mp3",
                    "questionEn": "When did Tom join the beach cleanup team?",
                    "prepareSec": 10,
                    "recordSec": 10,
                    "keyPoints": ["last weekend"],
                    "references": ["Last weekend."],
                },
                {
                    "questionAudio": "audio/partB_q2.mp3",
                    "questionEn": "Which beach did the volunteers visit?",
                    "prepareSec": 10,
                    "recordSec": 10,
                    "keyPoints": ["eastern beach"],
                    "references": ["The eastern beach."],
                },
                {
                    "questionAudio": "audio/partB_q3.mp3",
                    "questionEn": "How many volunteers joined the cleanup?",
                    "prepareSec": 10,
                    "recordSec": 10,
                    "keyPoints": ["thirty"],
                    "references": ["About thirty."],
                },
                {
                    "questionAudio": "audio/partB_q4.mp3",
                    "questionEn": "Who worked together with the students?",
                    "prepareSec": 10,
                    "recordSec": 10,
                    "keyPoints": ["teachers"],
                    "references": ["Teachers."],
                },
                {
                    "questionAudio": "audio/partB_q5.mp3",
                    "questionEn": "What did Tom learn from the activity?",
                    "prepareSec": 10,
                    "recordSec": 10,
                    "keyPoints": ["small habits"],
                    "references": ["Small habits keep the ocean clean."],
                },
            ],
        },
        "partC": {
            "title": "Part C Retelling（故事复述）",
            "fullScore": 24,
            "storyHintZh": "梗概：Tom 参加社区河畔植树活动，克服下雨困难并与同伴种下四十棵树苗。",
            "keywords": [
                {"en": "river", "zh": "河流"},
                {"en": "sapling", "zh": "树苗"},
                {"en": "rain", "zh": "下雨"},
                {"en": "teamwork", "zh": "团队合作"},
                {"en": "forest", "zh": "树林"},
            ],
            "storyAudio": "audio/partC_story.mp3",
            "storyTranscript": PART_C_TEXT,
            "playCount": 2,
            "prepareSec": 60,
            "recordSec": 120,
            "keyPoints": [
                "Tom joined a tree planting project",
                "He felt worried at first",
                "A volunteer taught him how to plant",
                "It rained halfway through the morning",
                "They planted forty trees by noon",
            ],
            "sampleAnswer": "Last Saturday, Tom joined a community tree planting project near the river.",
        },
    }
    dialogue_lines = [
        {"speaker": "M", "text": "Hi Mary, I joined a beach cleanup team last weekend."},
        {"speaker": "W", "text": "That sounds meaningful. Where did you go?"},
    ]
    return json.dumps({"manifest": manifest, "dialogueLines": dialogue_lines}, ensure_ascii=False)


class GeneratePaperJobStoreTests(unittest.TestCase):
    def test_monotonic_progress_success_and_download(self) -> None:
        store = paper_job_store.PaperJobStore(max_jobs=10)
        created = store.create_job(
            paper_id="celst-e2e-1",
            difficulty="standard",
            topic="海岸保护",
        )
        jid = created["job_id"]
        self.assertEqual(created["status"], "queued")
        self.assertEqual(created["progress"], 0)
        self.assertIsNone(created["download_url"])
        self.assertEqual(len(created["steps"]), 6)

        prev = 0
        for key, _, _ in paper_job_store.PAPER_JOB_STEPS:
            store.start_step(jid, key, detail=f"start {key}")
            s1 = store.get_job(jid)
            self.assertIsNotNone(s1)
            assert s1 is not None
            self.assertGreaterEqual(s1["progress"], prev)
            prev = s1["progress"]

            store.complete_step(jid, key, detail=f"done {key}")
            s2 = store.get_job(jid)
            self.assertIsNotNone(s2)
            assert s2 is not None
            self.assertGreaterEqual(s2["progress"], prev)
            prev = s2["progress"]

        with tempfile.TemporaryDirectory() as tmp:
            fake_zip = Path(tmp) / "celst-e2e-1.zip"
            fake_zip.write_bytes(b"PK\x03\x04test")
            store.mark_succeeded(
                jid,
                zip_path=fake_zip,
                headers={"X-Paper-Id": "celst-e2e-1"},
            )
            done = store.get_job(jid)
            assert done is not None
            self.assertEqual(done["status"], "succeeded")
            self.assertEqual(done["progress"], 100)
            self.assertTrue(done["download_ready"])
            self.assertEqual(done["download_url"], "/papers/celst-e2e-1.zip")
            self.assertTrue(all(s["status"] == "done" for s in done["steps"]))

            info = store.get_download_info(jid)
            self.assertIsNotNone(info)
            assert info is not None
            self.assertEqual(info[0], fake_zip)
            self.assertEqual(info[1]["X-Paper-Id"], "celst-e2e-1")

    def test_failure_sanitizes_secrets_and_evicts_excess_jobs(self) -> None:
        store = paper_job_store.PaperJobStore(max_jobs=2)
        j1 = store.create_job(paper_id="p1", difficulty="basic", topic="t1")
        j2 = store.create_job(paper_id="p2", difficulty="standard", topic="t2")
        j3 = store.create_job(paper_id="p3", difficulty="challenge", topic="t3")

        fake_bearer = "secret-token-" + "123"
        fake_gem = "AIzaSy" + "FakeKey" + "123456"
        fake_spark = "ak-" + "abcdef" + "123456"
        fake_coa = "coa_" + "abcdef" + "123456"
        fake_q = "my" + "secret"
        store.start_step(j2["job_id"], "llm_script")
        store.mark_failed(
            j2["job_id"],
            f"HTTP 401 Bearer {fake_bearer} {fake_gem} {fake_spark} {fake_coa} ?key={fake_q}",
            step_key="llm_script",
        )
        snap = store.get_job(j2["job_id"])
        assert snap is not None
        self.assertEqual(snap["status"], "failed")
        self.assertNotIn(fake_bearer, snap["error"])
        self.assertNotIn(fake_gem, snap["error"])
        self.assertNotIn(fake_spark, snap["error"])
        self.assertNotIn(fake_coa, snap["error"])
        self.assertNotIn(fake_q, snap["error"])
        self.assertIn("***", snap["error"])

        # max_jobs=2 keeps the two most recent records
        self.assertIsNone(store.get_job(j1["job_id"]))
        self.assertIsNotNone(store.get_job(j2["job_id"]))
        self.assertIsNotNone(store.get_job(j3["job_id"]))


class GeneratePaperEndToEndTests(unittest.TestCase):
    def test_full_pipeline_produces_valid_standard_zip_without_mp4(self) -> None:
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed on host")

        paper_id = "celst-e2e-pack"
        parsed = apg.extract_json(f"<think>draft</think>\n```json\n{_build_valid_llm_payload(paper_id)}\n```")
        manifest = parsed["manifest"]
        dialogue_lines = parsed["dialogueLines"]

        errors = apg.check(manifest, dialogue_lines)
        self.assertEqual(errors, [], f"apg.check failed: {errors}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mp3_sample = tmp_path / "sample.mp3"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=0.6",
                    "-ac",
                    "1",
                    "-ar",
                    "24000",
                    "-b:a",
                    "64k",
                    str(mp3_sample),
                ],
                check=True,
                capture_output=True,
            )
            mp3_bytes = mp3_sample.read_bytes()
            self.assertGreater(len(mp3_bytes), 1024)

            zip_path = tmp_path / f"{paper_id}.zip"
            forbidden_ext = ".celst" + ".zip"
            self.assertFalse(zip_path.name.endswith(forbidden_ext))
            audio_names = validate_pack.referenced_audio(manifest)
            self.assertEqual(len(audio_names), 11)

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                for name in audio_names:
                    zf.writestr(name, mp3_bytes)

            self.assertEqual(validate_pack.validate(str(zip_path)), [])

            # Simulate Part A clip_playlist + subtitle timeline repack (no video/partA.mp4)
            subtitles = [
                {"startMs": 0, "endMs": 20000, "text": "Every morning along the quiet coast."},
                {"startMs": 20500, "endMs": 42000, "text": "Sunlight slowly rises above the distant hills."},
                {"startMs": 42500, "endMs": 60000, "text": "Volunteers protect local marine habitats."},
            ]
            repack_path = tmp_path / f"{paper_id}.repack.zip"
            with zipfile.ZipFile(zip_path, "r") as zin, zipfile.ZipFile(
                repack_path, "w", compression=zipfile.ZIP_DEFLATED
            ) as zout:
                for item in zin.infolist():
                    if item.filename in ("manifest.json", "video/partA.mp4"):
                        continue
                    zout.writestr(item, zin.read(item.filename))
                updated = json.loads(zin.read("manifest.json").decode("utf-8"))
                updated["partA"]["videoSource"] = {
                    "provider": "coverr",
                    "mode": "clip_playlist",
                    "hasAudioTrack": False,
                    "durationMs": 60000,
                    "clips": [
                        {
                            "url": "https://cdn.example.com/clip1.mp4",
                            "durationMs": 30000,
                            "kind": "video",
                        },
                        {
                            "url": "https://cdn.example.com/clip2.mp4",
                            "durationMs": 30000,
                            "kind": "video",
                        },
                    ],
                }
                updated["partA"]["subtitles"] = subtitles
                updated["partC"]["recordSec"] = 120
                zout.writestr("manifest.json", json.dumps(updated, ensure_ascii=False, indent=2).encode("utf-8"))

            self.assertEqual(validate_pack.validate(str(repack_path)), [])
            with zipfile.ZipFile(repack_path, "r") as zchk:
                names = set(zchk.namelist())
                self.assertIn("manifest.json", names)
                self.assertNotIn("video/partA.mp4", names)
                mp3_files = [n for n in names if n.startswith("audio/") and n.endswith(".mp3")]
                self.assertEqual(len(mp3_files), 11)
                loaded = json.loads(zchk.read("manifest.json").decode("utf-8"))
                self.assertEqual(loaded["partC"]["recordSec"], 120)
                self.assertEqual(loaded["partA"]["videoSource"]["mode"], "clip_playlist")
                last_end = -1
                for cue in loaded["partA"]["subtitles"]:
                    self.assertGreaterEqual(cue["startMs"], last_end)
                    self.assertGreater(cue["endMs"], cue["startMs"])
                    last_end = cue["endMs"]

    def test_app_py_exposes_generate_paper_job_routes_and_health_flag(self) -> None:
        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")

        routes: set[tuple[str, str]] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and isinstance(dec.func.value, ast.Name)
                        and dec.func.value.id == "app"
                        and dec.func.attr in ("get", "post")
                        and dec.args
                        and isinstance(dec.args[0], ast.Constant)
                    ):
                        routes.add((dec.func.attr.upper(), str(dec.args[0].value)))

        expected = {
            ("POST", "/api/generate-paper"),
            ("POST", "/api/generate-paper/jobs"),
            ("POST", "/api/generate-paper/jobs/cancel"),
            ("GET", "/api/generate-paper/jobs/{job_id}"),
            ("POST", "/api/generate-paper/jobs/{job_id}/cancel"),
            ("GET", "/api/generate-paper/jobs/{job_id}/download"),
            ("GET", "/api/llm/probe"),
            ("GET", "/health"),
        }
        self.assertTrue(expected.issubset(routes), f"Missing routes: {expected - routes}")
        self.assertIn('"generate_paper_jobs": True', src)
        self.assertIn('"generate_paper_job_cancel": True', src)
        self.assertIn('"generation_strategy":', src)
        self.assertIn("async def _adjust_part_c_story_length(", src)
        self.assertIn("async def get_generate_paper_job(", src)
        self.assertIn("_run_subprocess_async", src)
        self.assertNotIn("asyncio.to_thread(\n                subprocess.run", src)
        self.assertIn("no-store", src)
        self.assertNotIn("status_code=502", src)
        self.assertIn("@app.exception_handler(Exception)", src)
        self.assertIn("def _sanitize_http_headers(", src)
        dl_fn = next(
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "download_generate_paper_job"
        )
        dl_segment = ast.get_source_segment(src, dl_fn) or ""
        self.assertIn("token: Optional[str] = Query(default=None)", dl_segment)
        self.assertIn("_check_token(x_access_token or token, request=request)", dl_segment)
        self.assertIn("content-disposition", dl_segment)
        self.assertIn("Access-Control-Allow-Origin", dl_segment)

        # Verify _sanitize_http_headers strips CR/LF and non-latin-1 characters safely
        helper_fn = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_sanitize_http_headers"
        )
        ns: dict[str, object] = {}
        exec(compile(ast.Module(body=[helper_fn], type_ignores=[]), "<sanitize>", "exec"), ns)
        sanitize_fn = ns["_sanitize_http_headers"]
        sanitized = sanitize_fn(
            {
                "X-Paper-Id": "p1\r\nInjected",
                "X-LLM-Provider": "spark:模型",
                " ": "ignored",
            }
        )
        self.assertEqual(sanitized["X-Paper-Id"], "p1 Injected")
        self.assertEqual(sanitized["X-LLM-Provider"], "spark:??")
        self.assertEqual(list(sanitized.keys()), ["X-Paper-Id", "X-LLM-Provider"])
        for v in sanitized.values():
            v.encode("latin-1")

        part_a_src = (ROOT_DIR / "server" / "part_a_video.py").read_text(encoding="utf-8")
        part_a_tree = ast.parse(part_a_src, filename="server/part_a_video.py")
        build_fn = next(
            node
            for node in part_a_tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "build_part_a_audio_and_playlist"
        )
        build_segment = ast.get_source_segment(part_a_src, build_fn) or ""
        self.assertIn("_run_subprocess_async", build_segment)
        self.assertIn("_probe_duration_async", build_segment)
        self.assertNotIn("subprocess.run", build_segment)

    def test_app_py_part_a_fallback_preserves_video_source_and_subtitles(self) -> None:
        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")
        fn_names = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertIn("_build_fallback_part_a_meta", fn_names)
        self.assertIn("_repack_part_a_metadata", fn_names)

        # Execute the pure helper functions directly without requiring fastapi/httpx installed locally.
        import re
        from server import part_a_video

        ns = {
            "Path": Path,
            "Optional": __import__("typing").Optional,
            "zipfile": zipfile,
            "json": json,
            "shutil": shutil,
            "part_a_video": part_a_video,
            "validate_pack": validate_pack,
            "count_english_words": lambda text: len(re.findall(r"[A-Za-z]+(?:['-][A-Za-z]+)*", text or "")),
        }
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in (
                "_build_fallback_part_a_meta",
                "_repack_part_a_metadata",
            ):
                mod_node = ast.Module(body=[node], type_ignores=[])
                exec(compile(mod_node, "server/app.py", "exec"), ns)

        build_fallback = ns["_build_fallback_part_a_meta"]
        repack_meta = ns["_repack_part_a_metadata"]

        manifest = json.loads(_build_valid_llm_payload("fallback-test"))["manifest"]
        if shutil.which("ffmpeg"):
            with tempfile.TemporaryDirectory(prefix="celst-tone-") as tone_td:
                mp3_path = Path(tone_td) / "tone.mp3"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        "sine=frequency=440:duration=1.2",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-b:a",
                        "64k",
                        str(mp3_path),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                tone_bytes = mp3_path.read_bytes()
        else:
            tone_bytes = b"ID3" + (b"\x00" * 2048)

        with tempfile.TemporaryDirectory(prefix="celst-fallback-e2e-") as td:
            td_path = Path(td)
            zip_path = td_path / "fallback-test.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                zout.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                for name in [
                    "audio/partA.mp3",
                    "audio/partB_dialogue.mp3",
                    "audio/partB_reply1.mp3",
                    "audio/partB_reply2.mp3",
                    "audio/partB_reply3.mp3",
                    "audio/partB_q1.mp3",
                    "audio/partB_q2.mp3",
                    "audio/partB_q3.mp3",
                    "audio/partB_q4.mp3",
                    "audio/partB_q5.mp3",
                    "audio/partC_story.mp3",
                ]:
                    zout.writestr(name, tone_bytes)

            prefetched = {
                "theme": "urban morning park",
                "video_source": "coverr",
                "clips": [
                    {
                        "url": "https://cdn.coverr.co/videos/test-1/1080p.mp4",
                        "fallback_url": "https://cdn.coverr.co/videos/test-1/360p.mp4",
                        "poster_url": "https://cdn.coverr.co/videos/test-1/thumbnail?width=640",
                        "kind": "video",
                        "source": "coverr",
                        "asset_id": "test-1",
                        "title": "Park Walk",
                    },
                    {
                        "url": "https://cdn.coverr.co/videos/test-2/1080p.mp4",
                        "fallback_url": "https://cdn.coverr.co/videos/test-2/360p.mp4",
                        "poster_url": "https://cdn.coverr.co/videos/test-2/thumbnail?width=640",
                        "kind": "video",
                        "source": "coverr",
                        "asset_id": "test-2",
                        "title": "Morning Light",
                    },
                ],
            }
            meta = build_fallback(zip_path, manifest["partA"]["text"], prefetched, td_path)
            self.assertIsNotNone(meta)
            ok = repack_meta(zip_path, td_path, "fallback-test", meta, replace_audio=False)
            self.assertTrue(ok)
            self.assertEqual(validate_pack.validate(str(zip_path)), [])

            with zipfile.ZipFile(zip_path, "r") as zchk:
                loaded = json.loads(zchk.read("manifest.json").decode("utf-8"))
                self.assertEqual(loaded["partA"]["videoSource"]["mode"], "clip_playlist")
                self.assertGreater(len(loaded["partA"]["videoSource"]["clips"]), 0)
                expected_chunks = part_a_video.build_subtitle_chunks(manifest["partA"]["text"])
                subs = loaded["partA"]["subtitles"]
                self.assertEqual([c["text"] for c in subs], expected_chunks)
                self.assertTrue(all(len(c["text"]) <= part_a_video.PARTA_SUBTITLE_MAX_CHARS for c in subs))
                self.assertEqual(" ".join(c["text"] for c in subs), manifest["partA"]["text"])
                for a, b in zip(subs, subs[1:]):
                    self.assertLessEqual(a["endMs"], b["startMs"])
                self.assertIn("audio/partA.mp3", zchk.namelist())
                self.assertNotIn("video/partA.mp4", zchk.namelist())

    def test_parse_paper_response_derives_dialogue_lines_from_transcript(self) -> None:
        ns = self._load_app_parse_helpers()

        parse_paper = ns["_parse_paper_response"]
        manifest = json.loads(_build_valid_llm_payload("derive-lines"))["manifest"]
        raw = json.dumps({"manifest": manifest}, ensure_ascii=False)
        parsed_manifest, lines = parse_paper(raw)
        self.assertEqual(parsed_manifest["id"], "derive-lines")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["speaker"], "M")
        self.assertEqual(lines[1]["speaker"], "F")

        # Missing required questionEn in fiveAnswers triggers ValueError for failover
        bad_manifest = json.loads(_build_valid_llm_payload("bad-q"))["manifest"]
        bad_manifest["partB"]["fiveAnswers"][2]["questionEn"] = ""
        with self.assertRaisesRegex(ValueError, "questionEn"):
            parse_paper(json.dumps({"manifest": bad_manifest}, ensure_ascii=False))

        # Root-level partA/partB/partC with snake_case aliases are normalized cleanly
        root_alias_payload = {
            "id": "root-alias",
            "title": "AI 模拟卷 · 别名测试",
            "part_a": bad_manifest["partA"],
            "part_b": {
                "scenario_zh": bad_manifest["partB"]["scenarioZh"],
                "dialogue_transcript": bad_manifest["partB"]["dialogueTranscript"],
                "three_questions": [
                    {
                        "prompt_zh": q["promptZh"],
                        "computer_reply_transcript": q["computerReplyTranscript"],
                    }
                    for q in bad_manifest["partB"]["threeQuestions"]
                ],
                "five_answers": [
                    {
                        "question_en": "What did Tom do?" if not q["questionEn"] else q["questionEn"],
                    }
                    for q in bad_manifest["partB"]["fiveAnswers"]
                ],
            },
            "part_c": {
                "story_transcript": bad_manifest["partC"]["storyTranscript"],
                "story_hint_zh": bad_manifest["partC"]["storyHintZh"],
                "keywords": bad_manifest["partC"]["keywords"],
                "key_points": bad_manifest["partC"]["keyPoints"],
            },
        }
        norm_manifest, norm_lines = parse_paper(json.dumps(root_alias_payload, ensure_ascii=False))
        self.assertIn("partA", norm_manifest)
        self.assertEqual(len(norm_manifest["partB"]["threeQuestions"]), 3)
        self.assertEqual(len(norm_manifest["partB"]["fiveAnswers"]), 5)
        self.assertEqual(len(norm_lines), 2)

    def test_paper_job_store_fine_grained_progress_and_client_tracking(self) -> None:
        import time
        from server.paper_job_store import PaperJobStore

        store = PaperJobStore()
        created = store.create_job(
            paper_id="prog-1",
            difficulty="standard",
            topic="测试",
            client_id="cli-abc",
        )
        jid = created["job_id"]
        self.assertEqual(store.count_active_jobs(), 1)
        self.assertEqual(store.active_job_ids_for_client("cli-abc"), [jid])

        # Starting llm_script (weight 35) after video_clips (weight 15) must NOT jump by +12%
        store.complete_step(jid, "video_clips")
        store.start_step(jid, "llm_script")
        s_start = store.get_job(jid)
        assert s_start is not None
        self.assertLessEqual(s_start["progress"], 18)

        store.update_step_progress(jid, "llm_script", 0.30, detail="partB")
        s_mid = store.get_job(jid)
        assert s_mid is not None
        self.assertGreater(s_mid["progress"], s_start["progress"])
        self.assertLess(s_mid["progress"], 35)

        store.update_step_progress(jid, "llm_script", 0.80, detail="partC")
        s_hi = store.get_job(jid)
        assert s_hi is not None
        self.assertGreater(s_hi["progress"], s_mid["progress"])

        # Stale detection respects touch_job
        store._jobs[jid]["last_seen_at"] = time.time() - 200.0
        self.assertEqual(store.find_stale_active_job_ids(120.0), [jid])
        store.touch_job(jid)
        self.assertEqual(store.find_stale_active_job_ids(120.0), [])

    def test_paper_job_store_cancel_is_terminal_and_idempotent(self) -> None:
        from server.paper_job_store import PaperJobStore

        store = PaperJobStore()
        created = store.create_job(paper_id="cancel-1", difficulty="standard", topic="校园马拉松")
        jid = created["job_id"]
        self.assertFalse(store.is_cancelled(jid))

        store.start_step(jid, "video_clips", detail="抓取中")
        cancelled = store.mark_cancelled(jid)
        self.assertIsNotNone(cancelled)
        assert cancelled is not None
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertTrue(store.is_cancelled(jid))
        self.assertEqual(cancelled["message"], "用户已取消出卷")

        # Idempotent cancel and no transition back to running/succeeded/failed
        cancelled_again = store.mark_cancelled(jid, reason="再次取消")
        assert cancelled_again is not None
        self.assertEqual(cancelled_again["status"], "cancelled")
        self.assertEqual(cancelled_again["message"], "用户已取消出卷")

        store.start_step(jid, "llm_script", detail="不应生效")
        store.complete_step(jid, "llm_script", detail="不应生效")
        store.mark_succeeded(jid, zip_path="/tmp/fake.zip")
        store.mark_failed(jid, "late error")
        snap = store.get_job(jid)
        assert snap is not None
        self.assertEqual(snap["status"], "cancelled")
        self.assertIsNone(store.get_download_info(jid))

        # Succeeded/failed jobs remain immutable when cancel is requested
        done_job = store.create_job(paper_id="done-1", difficulty="basic", topic="生态办公楼")
        done_id = done_job["job_id"]
        store.mark_succeeded(done_id, zip_path="/tmp/done.zip")
        after_cancel = store.mark_cancelled(done_id)
        assert after_cancel is not None
        self.assertEqual(after_cancel["status"], "succeeded")
        self.assertFalse(store.is_cancelled(done_id))

    def test_paper_job_store_cancel_by_paper_id_and_precancel_tombstone(self) -> None:
        import time
        from server.paper_job_store import PaperJobStore

        store = PaperJobStore()
        first = store.create_job(paper_id="dup-pid", difficulty="basic", topic="慢旅行")
        time.sleep(0.01)
        second = store.create_job(paper_id="dup-pid", difficulty="standard", topic="古扇展览")

        found = store.find_job_by_paper_id("dup-pid")
        assert found is not None
        self.assertEqual(found["job_id"], second["job_id"])
        self.assertNotEqual(found["job_id"], first["job_id"])
        self.assertIsNone(store.find_job_by_paper_id("missing-pid"))

        self.assertFalse(store.consume_cancelled_paper_id("race-pid"))
        store.record_cancelled_paper_id("race-pid")
        self.assertTrue(store.consume_cancelled_paper_id("race-pid"))
        self.assertFalse(store.consume_cancelled_paper_id("race-pid"))

        # Expired tombstone is pruned and not consumed
        store.record_cancelled_paper_id("stale-pid")
        store._cancelled_paper_ids["stale-pid"] = time.time() - 301.0
        self.assertFalse(store.consume_cancelled_paper_id("stale-pid"))

    def test_cancellable_subprocess_kills_process_group_on_cancel(self) -> None:
        import asyncio
        import os
        import time
        from server import part_a_video

        if os.name != "posix":
            self.skipTest("process group cancellation test requires POSIX")

        with tempfile.TemporaryDirectory(prefix="celst-cancel-pg-") as td:
            pid_file = Path(td) / "pids.txt"
            child_code = (
                "import os, subprocess, sys, time; "
                "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "open(sys.argv[1], 'w').write(f'{os.getpid()}\\n{gc.pid}\\n'); "
                "time.sleep(60)"
            )

            async def _run() -> list[int]:
                task = asyncio.create_task(
                    part_a_video._run_subprocess_async(
                        [sys.executable, "-c", child_code, str(pid_file)],
                        timeout=30.0,
                        capture_output=True,
                    )
                )
                deadline = time.monotonic() + 5.0
                pids: list[int] = []
                while time.monotonic() < deadline:
                    if pid_file.exists():
                        lines = [ln.strip() for ln in pid_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                        if len(lines) >= 2:
                            pids = [int(lines[0]), int(lines[1])]
                            break
                    await asyncio.sleep(0.05)
                self.assertEqual(len(pids), 2, "child and grandchild PIDs were not recorded")

                started_cancel = time.monotonic()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertLess(time.monotonic() - started_cancel, 5.0)
                return pids

            pids = asyncio.run(_run())
            deadline = time.monotonic() + 1.0
            for pid in pids:
                alive = True
                while time.monotonic() < deadline:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        alive = False
                        break
                    time.sleep(0.05)
                self.assertFalse(alive, f"process {pid} was still alive after cancellation")

    def test_publish_and_unpublish_generated_paper_atomic(self) -> None:
        import datetime
        import os
        import random
        import threading

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")

        with tempfile.TemporaryDirectory(prefix="celst-pub-") as td:
            td_path = Path(td)
            staged_zip = td_path / "staged.zip"
            staged_zip.write_bytes(b"PK\x03\x04staged-zip-content")
            gen_dir = td_path / "generated_papers"

            ns = {
                "Path": Path,
                "GENERATED_DIR": gen_dir,
                "_GENERATED_INDEX_LOCK": threading.Lock(),
                "shutil": shutil,
                "os": os,
                "random": random,
                "json": json,
                "datetime": datetime,
            }
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name in (
                    "_publish_generated_paper",
                    "_unpublish_generated_paper",
                ):
                    exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)

            publish_fn = ns["_publish_generated_paper"]
            unpublish_fn = ns["_unpublish_generated_paper"]

            final_zip = publish_fn(
                staged_zip,
                {"id": "celst-pub-1", "title": "AI 模拟卷 · 测试"},
                "测试",
            )
            self.assertTrue(final_zip.exists())
            self.assertEqual(final_zip, gen_dir / "celst-pub-1.zip")
            idx_data = json.loads((gen_dir / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(len(idx_data), 1)
            self.assertEqual(idx_data[0]["id"], "celst-pub-1")

            unpublish_fn("celst-pub-1")
            self.assertFalse(final_zip.exists())
            idx_after = json.loads((gen_dir / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx_after, [])

    def test_adjust_word_count_retries_iteratively_with_direction(self) -> None:
        import asyncio
        import re
        import types

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")

        seen_prompts_c: list[str] = []
        replies_c = [
            " ".join(["word"] * 154),  # still short, closer than 142
            " ".join(["word"] * 195),  # valid!
        ]

        async def fake_gen_c(topic, paper_id, difficulty, override_prompt=None, system_text=None, parse_fn=None):
            seen_prompts_c.append(str(override_prompt or ""))
            raw = json.dumps({"storyTranscript": replies_c.pop(0)})
            return types.SimpleNamespace(parsed=parse_fn(raw))

        seen_prompts_a: list[str] = []
        replies_a = [
            " ".join(["word"] * 88),   # still short, closer than 80
            " ".join(["word"] * 104),  # valid!
        ]

        async def fake_gen_a(topic, paper_id, difficulty, override_prompt=None, system_text=None, parse_fn=None):
            seen_prompts_a.append(str(override_prompt or ""))
            raw = json.dumps({"text": replies_a.pop(0)})
            return types.SimpleNamespace(parsed=parse_fn(raw))

        ns: dict = {
            "asyncio": asyncio,
            "re": re,
            "apg": apg,
            "_format_clip_descriptions": lambda pref: "clip desc",
            "_generate_with_failover": fake_gen_c,
        }
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in (
                "count_english_words",
                "_adjust_part_a_text_length",
                "_adjust_part_c_story_length",
            ):
                exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)

        out_c = asyncio.run(ns["_adjust_part_c_story_length"](" ".join(["word"] * 142), "t", "p1", "standard"))
        self.assertEqual(ns["count_english_words"](out_c), 195)
        self.assertEqual(len(seen_prompts_c), 2)
        self.assertIn("142", seen_prompts_c[0])
        self.assertIn("154", seen_prompts_c[1])
        self.assertIn("偏短", seen_prompts_c[0])

        ns["_generate_with_failover"] = fake_gen_a
        out_a = asyncio.run(ns["_adjust_part_a_text_length"](" ".join(["word"] * 80), {}, "t", "p1", "standard"))
        self.assertEqual(ns["count_english_words"](out_a), 104)
        self.assertEqual(len(seen_prompts_a), 2)
        self.assertIn("80", seen_prompts_a[0])
        self.assertIn("88", seen_prompts_a[1])
        self.assertIn("偏短", seen_prompts_a[0])

    def test_adjust_part_a_appends_extra_sentence_when_rewrites_fall_short(self) -> None:
        import asyncio
        import re
        import types
        from server import part_a_video

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")

        calls: list[str] = []

        async def fake_gen(topic, paper_id, difficulty, override_prompt=None, system_text=None, parse_fn=None):
            prompt = str(override_prompt or "")
            calls.append(prompt)
            if "extraSentence" in prompt:
                raw = json.dumps({"extraSentence": "Students smile proudly as warm sunlight fills the quiet room"})
            else:
                raw = json.dumps({"text": " ".join(["word"] * 92)})
            return types.SimpleNamespace(parsed=parse_fn(raw))

        ns: dict = {
            "asyncio": asyncio,
            "re": re,
            "apg": apg,
            "part_a_video": part_a_video,
            "_format_clip_descriptions": lambda pref: "clip desc",
            "_generate_with_failover": fake_gen,
        }
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in (
                "count_english_words",
                "_adjust_part_a_text_length",
            ):
                exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)

        out = asyncio.run(ns["_adjust_part_a_text_length"](" ".join(["word"] * 92), {}, "t", "p1", "standard"))
        wc = ns["count_english_words"](out)
        self.assertTrue(94 <= wc <= 115, f"expected 94..115, got {wc}")
        self.assertEqual(len(calls), 4)
        self.assertIn("extraSentence", calls[3])
        self.assertTrue(out.endswith("."))

    def test_part_a_synth_timeout_and_parallel_single_gap_wav(self) -> None:
        import asyncio
        import types
        from unittest import mock
        from server import part_a_video

        class _HangingCommunicate:
            def __init__(self, *args, **kwargs):
                pass

            async def save(self, path):
                await asyncio.Event().wait()

        fake_edge_tts = types.SimpleNamespace(Communicate=_HangingCommunicate)
        with (
            mock.patch.dict(sys.modules, {"edge_tts": fake_edge_tts}),
            mock.patch("asyncio.sleep", new=mock.AsyncMock()),
            tempfile.TemporaryDirectory() as td,
        ):
            out_mp3 = Path(td) / "s0.mp3"
            with self.assertRaises(asyncio.TimeoutError):
                asyncio.run(
                    part_a_video._synth_edge_tts(
                        "Hello world.",
                        out_mp3,
                        "en-US-AndrewNeural",
                        timeout=0.05,
                    )
                )

        # Verify close-1006 on primary voice falls back cleanly to en-US-AriaNeural
        tried_voices: list[str] = []

        class _FallbackCommunicate:
            def __init__(self, _text, voice, **_kwargs):
                self.voice = voice
                tried_voices.append(voice)

            async def save(self, path):
                if self.voice == "en-US-AndrewNeural":
                    raise RuntimeError("close code 1006, received: turn.start")
                Path(path).write_bytes(b"ID3fallback")

        with (
            mock.patch.dict(sys.modules, {"edge_tts": types.SimpleNamespace(Communicate=_FallbackCommunicate)}),
            mock.patch("asyncio.sleep", new=mock.AsyncMock()),
            tempfile.TemporaryDirectory() as td,
        ):
            out_mp3 = Path(td) / "fb.mp3"
            asyncio.run(
                part_a_video._synth_edge_tts(
                    "Fallback check.",
                    out_mp3,
                    "en-US-AndrewNeural",
                    timeout=5.0,
                )
            )
            self.assertEqual(out_mp3.read_bytes(), b"ID3fallback")
            self.assertEqual(
                tried_voices,
                ["en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-AriaNeural"],
            )

        # Verify build_part_a_audio_and_playlist synthesizes concurrently and creates only one gap.wav
        in_flight = 0
        max_in_flight = 0
        ffmpeg_cmds: list[list[str]] = []

        async def _fake_synth(sent, out_path, voice=None):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            await asyncio.sleep(0.03)
            Path(out_path).write_bytes(b"mp3")
            in_flight -= 1
            return voice or "en-US-AndrewNeural"

        async def _fake_probe(path):
            return 10.0

        async def _fake_run(cmd, timeout=None, capture_output=False, env=None):
            ffmpeg_cmds.append(list(cmd))
            # Create the output file at the end of the ffmpeg command
            out_file = Path(cmd[-1])
            if out_file.suffix in (".wav", ".mp3"):
                out_file.write_bytes(b"data")
            return 0, b"", b""

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch("server.part_a_video.shutil.which", return_value="/usr/bin/ffmpeg"),
                mock.patch("server.part_a_video._synthesize_sentence", side_effect=_fake_synth),
                mock.patch("server.part_a_video._probe_duration_async", side_effect=_fake_probe),
                mock.patch("server.part_a_video._run_subprocess_async", side_effect=_fake_run),
            ):
                res = asyncio.run(
                    part_a_video.build_part_a_audio_and_playlist(
                        part_a_text=(
                            "First sentence is long enough here. "
                            "Second sentence is also long enough here. "
                            "Third sentence is clearly long enough here. "
                            "Fourth sentence wraps everything up nicely."
                        ),
                        out_dir=Path(td) / "out",
                        prefetched={"clips": [], "video_source": "gradient_fallback"},
                    )
                )
        self.assertGreaterEqual(max_in_flight, 2)
        self.assertEqual(len(res["subtitles"]), 4)
        anullsrc_cmds = [c for c in ffmpeg_cmds if "anullsrc=r=24000:cl=mono" in c]
        self.assertEqual(len(anullsrc_cmds), 1)
        anull_filter_cmds = [c for c in ffmpeg_cmds if "anull" in c]
        self.assertEqual(len(anull_filter_cmds), 0)

    def test_paper_job_store_section_steps_progress(self) -> None:
        store = paper_job_store.PaperJobStore()
        for sec, expected_first in (
            ("part_a", "video_clips"),
            ("part_b", "llm_script"),
            ("part_c", "llm_script"),
        ):
            snap = store.create_job(
                paper_id=f"sec-{sec}",
                difficulty="standard",
                topic="测试",
                section=sec,
            )
            self.assertEqual(snap["section"], sec)
            self.assertEqual(snap["steps"][0]["key"], expected_first)
            store.start_step(snap["job_id"], expected_first, detail="运行中")
            store.complete_step(snap["job_id"], expected_first, detail="完成")
            cur = store.get_job(snap["job_id"])
            assert cur is not None
            self.assertGreater(cur["progress"], 0)
            self.assertLess(cur["progress"], 100)
            store.mark_succeeded(snap["job_id"], zip_path=f"/tmp/{sec}.zip")
            done = store.get_job(snap["job_id"])
            assert done is not None
            self.assertEqual(done["progress"], 100)
            self.assertEqual(done["status"], "succeeded")

    def test_server_auth_attribute_references_exist(self) -> None:
        """Static AST check: every auth.<attr> used in app/community/assistant must exist in server/auth.py."""
        auth_src = (ROOT_DIR / "server" / "auth.py").read_text(encoding="utf-8")
        auth_tree = ast.parse(auth_src, filename="server/auth.py")
        defined: set[str] = set()
        for node in auth_tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    defined.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        defined.add(t.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                defined.add(node.target.id)

        for rel in ("server/app.py", "server/community.py", "server/assistant.py"):
            path = ROOT_DIR / rel
            if not path.exists():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "auth"
                ):
                    self.assertIn(
                        node.attr,
                        defined,
                        f"{rel}:{node.lineno} references missing auth.{node.attr}",
                    )

    def test_check_token_uses_get_optional_user(self) -> None:
        import hmac
        import os
        import types
        from unittest import mock

        class _FakeHTTPException(Exception):
            def __init__(self, status_code: int, detail: str = "") -> None:
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")
        fake_auth = types.SimpleNamespace(get_optional_user=lambda _req: None)
        ns: dict = {
            "Optional": __import__("typing").Optional,
            "Request": object,
            "auth": fake_auth,
            "os": os,
            "hmac": hmac,
            "HTTPException": _FakeHTTPException,
        }
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "_check_token":
                exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)
        check_token = ns["_check_token"]

        with mock.patch.dict(os.environ, {"ACCESS_TOKEN": "srv-secret"}, clear=False):
            with self.assertRaises(_FakeHTTPException) as ctx:
                check_token(None, request=object())
            self.assertEqual(ctx.exception.status_code, 401)
            # Valid static token passes
            check_token("srv-secret", request=object())
            # Authenticated user session bypasses static token
            fake_auth.get_optional_user = lambda _req: {"user_id": "u1"}
            check_token(None, request=object())

    def _load_app_parse_helpers(self) -> dict:
        import re
        from typing import Any

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")
        wanted = {
            "_parse_dialogue_lines_from_transcript",
            "_sanitize_dialogue_lines",
            "_pick_alias",
            "_normalize_str_list",
            "_coerce_dict_list",
            "_normalize_part_b",
            "_normalize_part_c",
            "_parse_paper_response",
            "_parse_section_response",
        }
        ns: dict = {"re": re, "apg": apg, "Any": Any}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in wanted:
                exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)
        return ns

    def test_parse_section_and_paper_responses_aliases_and_validation(self) -> None:
        ns = self._load_app_parse_helpers()
        parse_sec = ns["_parse_section_response"]
        parse_full = ns["_parse_paper_response"]

        # part_a wrapped in manifest
        sec_a, dl_a = parse_sec(
            json.dumps({"manifest": {"part_a": {"text": PART_A_TEXT}}}),
            "part_a",
        )
        self.assertIn("partA", sec_a)
        self.assertEqual(sec_a["partA"]["modelAudio"], "media/partA/audio.mp3")
        self.assertEqual(dl_a, [])

        # part_b with snake_case aliases
        pb_raw = {
            "manifest": {
                "part_b": {
                    "scenario_zh": "角色：Mary。任务：与Tom对话。",
                    "dialogue_transcript": "M: Hi Mary.\nW: Hello Tom.",
                    "three_questions": [
                        {"prompt_zh": f"问题{i}", "computer_reply_transcript": f"Reply {i}."}
                        for i in range(1, 4)
                    ],
                    "five_answers": [
                        {"question_en": f"Question {i}?"}
                        for i in range(1, 6)
                    ],
                }
            }
        }
        sec_b, dl_b = parse_sec(json.dumps(pb_raw), "part_b")
        self.assertEqual(len(sec_b["partB"]["threeQuestions"]), 3)
        self.assertEqual(len(sec_b["partB"]["fiveAnswers"]), 5)
        self.assertEqual(len(dl_b), 2)

        # part_b missing scenarioZh must raise ValueError so failover retries
        bad_pb = json.loads(json.dumps(pb_raw))
        bad_pb["manifest"]["part_b"]["scenario_zh"] = "   "
        with self.assertRaises(ValueError):
            parse_sec(json.dumps(bad_pb), "part_b")

        # part_b missing questionEn must raise ValueError
        bad_pb2 = json.loads(json.dumps(pb_raw))
        bad_pb2["manifest"]["part_b"]["five_answers"][2]["question_en"] = ""
        with self.assertRaises(ValueError):
            parse_sec(json.dumps(bad_pb2), "part_b")

        # part_b trims >3 valid threeQuestions and >5 valid fiveAnswers
        over_pb = {
            "partB": {
                "scenarioZh": "角色：Mary。任务：与Tom对话。",
                "dialogueTranscript": "M: Hi Mary.\nW: Hello Tom.",
                "threeQuestions": [
                    {"promptZh": f"问题{i}", "computerReplyTranscript": f"Reply {i}."}
                    for i in range(1, 5)
                ],
                "fiveAnswers": [
                    {"questionEn": f"Question {i}?"}
                    for i in range(1, 8)
                ],
            }
        }
        over_sec_b, _ = parse_sec(json.dumps(over_pb), "part_b")
        self.assertEqual(len(over_sec_b["partB"]["threeQuestions"]), 3)
        self.assertEqual(over_sec_b["partB"]["threeQuestions"][0]["promptZh"], "问题1")
        self.assertEqual(over_sec_b["partB"]["threeQuestions"][2]["promptZh"], "问题3")
        self.assertEqual(len(over_sec_b["partB"]["fiveAnswers"]), 5)
        self.assertEqual(over_sec_b["partB"]["fiveAnswers"][4]["questionEn"], "Question 5?")

        # part_b normalizes dict-keyed threeQuestions/fiveAnswers and alias keys
        dict_pb = {
            "partB": {
                "scenarioZh": "角色：Mary。任务：与Tom对话。",
                "dialogueTranscript": "M: Hi Mary.\nW: Hello Tom.",
                "threeQuestions": {
                    "3": {"prompt": "第三问", "reply": "Reply 3."},
                    "1": {"prompt": "第一问", "reply": "Reply 1."},
                    "2": {"prompt": "第二问", "reply": "Reply 2."},
                },
                "fiveAnswers": {
                    f"q{i}": {"question": f"Q{i}?"}
                    for i in (5, 2, 1, 4, 3)
                },
            }
        }
        dict_sec_b, _ = parse_sec(json.dumps(dict_pb), "part_b")
        self.assertEqual(
            [q["promptZh"] for q in dict_sec_b["partB"]["threeQuestions"]],
            ["第一问", "第二问", "第三问"],
        )
        self.assertEqual(
            [q["computerReplyTranscript"] for q in dict_sec_b["partB"]["threeQuestions"]],
            ["Reply 1.", "Reply 2.", "Reply 3."],
        )
        self.assertEqual(
            [q["questionEn"] for q in dict_sec_b["partB"]["fiveAnswers"]],
            ["Q1?", "Q2?", "Q3?", "Q4?", "Q5?"],
        )

        # part_b < 3 valid threeQuestions raises ValueError with actual count
        under_pb = json.loads(json.dumps(pb_raw))
        under_pb["manifest"]["part_b"]["three_questions"] = under_pb["manifest"]["part_b"]["three_questions"][:2]
        with self.assertRaises(ValueError) as ctx_under:
            parse_sec(json.dumps(under_pb), "part_b")
        self.assertIn("partB.threeQuestions 必须正好 3 题", str(ctx_under.exception))
        self.assertIn("2", str(ctx_under.exception))

        # full paper also trims >3 threeQuestions and reports actual count when <3
        valid_full_over = json.loads(_build_valid_llm_payload("celst-val-over"))
        valid_full_over["manifest"]["partB"]["threeQuestions"].append(
            {"promptZh": "多余问题", "computerReplyTranscript": "Extra reply."}
        )
        valid_full_over["manifest"]["partB"]["fiveAnswers"].append({"questionEn": "Extra Q?"})
        norm_over, _ = parse_full(json.dumps(valid_full_over))
        self.assertEqual(len(norm_over["partB"]["threeQuestions"]), 3)
        self.assertEqual(len(norm_over["partB"]["fiveAnswers"]), 5)

        valid_full_under = json.loads(_build_valid_llm_payload("celst-val-under"))
        valid_full_under["manifest"]["partB"]["threeQuestions"] = (
            valid_full_under["manifest"]["partB"]["threeQuestions"][:1]
        )
        with self.assertRaises(ValueError) as ctx_full_under:
            parse_full(json.dumps(valid_full_under))
        self.assertIn("partB.threeQuestions 必须正好 3 题", str(ctx_full_under.exception))
        self.assertIn("1", str(ctx_full_under.exception))

        # part_c with snake_case aliases
        pc_raw = {
            "part_c": {
                "story_hint_zh": "梗概：Tom 参加植树。",
                "story_transcript": PART_C_TEXT,
                "keywords": [{"en": f"k{i}", "zh": f"词{i}"} for i in range(1, 6)],
                "key_points": ["Point 1", "Point 2"],
            }
        }
        sec_c, dl_c = parse_sec(json.dumps(pc_raw), "part_c")
        self.assertEqual(sec_c["partC"]["storyHintZh"], "梗概：Tom 参加植树。")
        self.assertEqual(len(sec_c["partC"]["keywords"]), 5)
        self.assertEqual(dl_c, [])

        # part_c missing storyHintZh or keyPoints must raise ValueError
        for missing_key in ("story_hint_zh", "key_points"):
            bad_pc = json.loads(json.dumps(pc_raw))
            bad_pc["part_c"][missing_key] = "" if missing_key == "story_hint_zh" else []
            with self.assertRaises(ValueError):
                parse_sec(json.dumps(bad_pc), "part_c")

        # full paper rejects missing scenarioZh / storyHintZh / keyPoints
        valid_full = json.loads(_build_valid_llm_payload("celst-val-1"))
        m, dl = parse_full(json.dumps(valid_full))
        self.assertEqual(len(dl), 2)
        self.assertIn("partA", m)
        bad_full = json.loads(json.dumps(valid_full))
        bad_full["manifest"]["partB"]["scenarioZh"] = ""
        with self.assertRaises(ValueError):
            parse_full(json.dumps(bad_full))
        bad_full2 = json.loads(json.dumps(valid_full))
        bad_full2["manifest"]["partC"]["keyPoints"] = []
        with self.assertRaises(ValueError):
            parse_full(json.dumps(bad_full2))

    def test_run_section_generation_outputs_isolated_section_zips(self) -> None:
        import asyncio
        import datetime
        import os
        import random
        import re
        import threading
        import types
        from typing import Any, Callable, Optional
        from server import part_a_video

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed on host")

        src = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        tree = ast.parse(src, filename="server/app.py")
        wanted_funcs = {
            "count_english_words",
            "_default_flow_dict",
            "_section_label_zh",
            "_format_clip_descriptions",
            "_publish_generated_paper",
            "_run_section_generation",
        }
        wanted_assigns = {"DIFFICULTY_GUIDANCE", "_SECTION_SYSTEM_PROMPTS"}

        with tempfile.TemporaryDirectory(prefix="celst-sec-e2e-") as td:
            td_path = Path(td)
            gen_dir = td_path / "generated_papers"
            sample_mp3 = td_path / "sample.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6",
                    "-ac", "1", "-ar", "24000", "-b:a", "64k", str(sample_mp3),
                ],
                check=True,
                capture_output=True,
            )
            sample_bytes = sample_mp3.read_bytes()

            full_payload = json.loads(_build_valid_llm_payload("sec-fixture"))
            section_payloads = {
                "part_a": ({"partA": full_payload["manifest"]["partA"]}, []),
                "part_b": ({"partB": full_payload["manifest"]["partB"]}, full_payload["dialogueLines"]),
                "part_c": ({"partC": full_payload["manifest"]["partC"]}, []),
            }

            async def _fake_prefetch(target_duration_sec=60.0, on_progress=None):
                return {"theme": "coast", "clips": [], "video_source": "gradient_fallback"}

            async def _fake_build_part_a(part_a_text, out_dir, prefetched, on_progress=None):
                out_dir = Path(out_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                ap = out_dir / "partA.mp3"
                ap.write_bytes(sample_bytes)
                return {
                    "audio_path": ap,
                    "video_source": {"provider": "gradient", "mode": "fallback", "clips": []},
                    "subtitles": [{"startMs": 0, "endMs": 600, "text": "Morning light."}],
                    "duration_sec": 58.0,
                    "voice_engine": "mock",
                    "video_source_name": "gradient_fallback",
                }

            async def _fake_stream_subproc(cmd, on_stdout_line=None, timeout=180.0, env=None):
                in_dir = Path(cmd[cmd.index("--in") + 1])
                papers_dir = Path(cmd[cmd.index("--papers-dir") + 1])
                sec_arg = cmd[cmd.index("--section") + 1]
                manifest = json.loads((in_dir / "manifest.json").read_text(encoding="utf-8"))
                out_zip = papers_dir / f"{manifest['id']}.zip"
                with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
                    for rel in validate_pack.referenced_audio(manifest, section=sec_arg):
                        zf.writestr(rel, sample_bytes)
                return 0, b"PROGRESS 1/1 done\n", b""

            async def _fake_gen(topic, paper_id, difficulty, prefetched=None, override_prompt=None, system_text=None, parse_fn=None, on_progress=None):
                for sec_key, val in section_payloads.items():
                    if system_text == ns["_SECTION_SYSTEM_PROMPTS"][sec_key]:
                        return types.SimpleNamespace(provider="spark (spark-x2.6-4b)", parsed=val)
                raise AssertionError("unexpected system prompt")

            async def _fake_host_part_a(paper_id, clips, target_duration_sec, r2_client=None, on_progress=None, is_cancelled=None, allow_refetch=True, query_hint=""):
                hosted_url = f"https://download.opencelst.cv/videos/part_a/{paper_id}.mp4"
                return {
                    "r2_key": f"videos/part_a/{paper_id}.mp4",
                    "hosted_url": hosted_url,
                    "video_source": part_a_video.build_r2_hosted_video_source(hosted_url, target_duration_sec, asset_id=paper_id),
                    "duration_sec": float(target_duration_sec),
                    "size_bytes": 123456,
                    "width": 1280,
                    "height": 720,
                    "source_providers": ["coverr"],
                }

            fake_part_a_video = types.SimpleNamespace(
                prefetch_random_part_a_clips=_fake_prefetch,
                build_part_a_audio_and_playlist=_fake_build_part_a,
                host_part_a_video_on_r2=_fake_host_part_a,
                _safe_float=part_a_video._safe_float,
                split_sentences=part_a_video.split_sentences,
                _run_subprocess_streaming_async=_fake_stream_subproc,
            )

            class _FakeHTTPExc(Exception):
                def __init__(self, status_code: int, detail: str = "") -> None:
                    super().__init__(detail)
                    self.status_code = status_code
                    self.detail = detail

            ns: dict = {
                "asyncio": asyncio,
                "datetime": datetime,
                "gc": __import__("gc"),
                "json": json,
                "os": os,
                "random": random,
                "re": re,
                "shutil": shutil,
                "sys": sys,
                "tempfile": tempfile,
                "zipfile": zipfile,
                "Path": Path,
                "Any": Any,
                "Callable": Callable,
                "Optional": Optional,
                "GEN_SEMAPHORE": asyncio.Semaphore(1),
                "GENERATED_DIR": gen_dir,
                "TOOLS_DIR": TOOLS_DIR,
                "_GENERATED_INDEX_LOCK": threading.Lock(),
                "part_a_video": fake_part_a_video,
                "apg": apg,
                "validate_pack": validate_pack,
                "HTTPException": _FakeHTTPExc,
                "_generate_with_failover": _fake_gen,
                "_adjust_part_a_text_length": lambda *a, **k: None,
                "_adjust_part_c_story_length": lambda *a, **k: None,
                "_use_lightweight_tts": lambda: False,
            }
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id in wanted_assigns for t in node.targets
                ):
                    exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted_funcs:
                    exec(compile(ast.Module(body=[node], type_ignores=[]), "server/app.py", "exec"), ns)

            run_sec = ns["_run_section_generation"]
            for sec in ("part_a", "part_b", "part_c"):
                final_zip, headers = asyncio.run(
                    run_sec(
                        paper_id=f"iso-{sec}",
                        section=sec,
                        difficulty="standard",
                        topic="海岸保护",
                    )
                )
                self.assertEqual(headers["X-Paper-Section"], sec)
                self.assertEqual(validate_pack.validate(str(final_zip)), [])
                with zipfile.ZipFile(final_zip, "r") as zf:
                    names = set(zf.namelist())
                    m = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertEqual(m["section"], sec)
                    audio_names = {n for n in names if n.endswith(".mp3")}
                    if sec == "part_a":
                        self.assertEqual(audio_names, {"media/partA/audio.mp3"})
                    elif sec == "part_b":
                        self.assertTrue(audio_names)
                        self.assertTrue(all(n.startswith("media/partB/") for n in audio_names))
                        self.assertEqual(m["flow"]["partBReplyPlayCount"], 2)
                        self.assertEqual(m["flow"]["partBReplyGapMs"], 2000)
                        self.assertEqual(m["flow"]["partBAnsPlayCount"], 2)
                        self.assertEqual(m["flow"]["partBAnsGapMs"], 2000)
                        for q in m["partB"]["threeQuestions"]:
                            self.assertEqual(q["replyPlayCount"], 2)
                            self.assertEqual(q["replyGapMs"], 2000)
                        for q in m["partB"]["fiveAnswers"]:
                            self.assertEqual(q["questionPlayCount"], 2)
                            self.assertEqual(q["questionGapMs"], 2000)
                            self.assertIs(q["includesLeadIn"], False)
                    else:
                        self.assertEqual(audio_names, {"media/partC/story.mp3"})

            idx_data = json.loads((gen_dir / "index.json").read_text(encoding="utf-8"))
            self.assertEqual({e["id"]: e["section"] for e in idx_data}, {
                "iso-part_a": "part_a",
                "iso-part_b": "part_b",
                "iso-part_c": "part_c",
            })


if __name__ == "__main__":
    unittest.main()
