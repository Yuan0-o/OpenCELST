#!/usr/bin/env python3
"""纯标准库测试：验证零 VPS 视频存储重构、video_resolver、part_a_video 与 import_real_papers。"""
from __future__ import annotations

import json
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = ROOT_DIR.parent
sys.path.insert(0, str(ROOT_DIR))

from server import part_a_video, video_resolver  # noqa: E402
from tools import import_real_papers  # noqa: E402


class VideoResolverUnitTests(unittest.TestCase):
    def test_validate_bvid_and_youtube_id(self) -> None:
        self.assertEqual(video_resolver.validate_bvid("BV1MS4y1673R"), "BV1MS4y1673R")
        with self.assertRaises(ValueError):
            video_resolver.validate_bvid("../etc/passwd")
        with self.assertRaises(ValueError):
            video_resolver.validate_bvid("av12345")

        self.assertEqual(video_resolver.validate_youtube_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        with self.assertRaises(ValueError):
            video_resolver.validate_youtube_id("bad")
        with self.assertRaises(ValueError):
            video_resolver.validate_youtube_id("bad/id/12345")

    def test_sign_wbi_params_deterministic(self) -> None:
        signed = video_resolver.sign_wbi_params(
            {"bvid": "BV1MS4y1673R", "cid": 32035898100, "qn": 64},
            img_key="7cd084941338484aae1ad9425b84077c",
            sub_key="4932caff0ff746eab6f01bf08b70ac45",
            wts=1700000000,
        )
        self.assertEqual(signed["wts"], "1700000000")
        self.assertEqual(len(signed["w_rid"]), 32)
        self.assertTrue(all(c in "0123456789abcdef" for c in signed["w_rid"]))

    def test_build_bilibili_and_youtube_results(self) -> None:
        bili = video_resolver.build_bilibili_result(
            bvid="BV1MS4y1673R",
            cid=32035898100,
            page=1,
            durl_item={
                "url": "https://upos-sz-mirrorcosov.bilivideo.com/test.mp4?deadline=1800000000",
                "backup_url": ["https://backup.example.com/test.mp4"],
                "length": 285773,
                "size": 12393826,
            },
            duration_ms=285773,
            quality=64,
        )
        self.assertEqual(bili["provider"], "bilibili")
        self.assertEqual(bili["mode"], "single_stream")
        self.assertTrue(bili["noReferrer"])
        self.assertEqual(bili["backupUrls"], ["https://backup.example.com/test.mp4"])
        self.assertIn("2027-", bili["expiresAt"])

        yt = video_resolver.build_youtube_result("dQw4w9WgXcQ", origin="https://opencelst.cv")
        self.assertEqual(yt["provider"], "youtube")
        self.assertEqual(yt["mode"], "youtube_embed")
        self.assertFalse(yt["cacheAllowed"])
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", yt["embedUrl"])
        self.assertIn("enablejsapi=1", yt["embedUrl"])
        self.assertIn("origin=https%3A%2F%2Fopencelst.cv", yt["embedUrl"])

    def test_ttl_cache(self) -> None:
        cache = video_resolver.TTLCache(max_size=2, default_ttl_sec=60.0)
        cache.set("a", 1)
        cache.set("b", 2)
        self.assertEqual(cache.get("a"), 1)
        cache.set("c", 3)  # evicts 'b'
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("a"), 1)
        self.assertEqual(cache.get("c"), 3)

    def test_part_a_video_playlist_and_r2_hosted_contract(self) -> None:
        src_code = (ROOT_DIR / "server" / "part_a_video.py").read_text(encoding="utf-8")
        self.assertIn("libx264", src_code)
        self.assertIn("host_part_a_video_on_r2", src_code)
        self.assertIn("videos/part_a/", src_code)
        self.assertNotIn("partA.mp4", src_code)
        self.assertNotIn("filetype:bitmap", src_code)

        plan = part_a_video.plan_timeline([6.0, 7.0, 6.5, 7.5, 6.0])
        self.assertGreaterEqual(plan["total_sec"], 40.0)
        playlist = part_a_video.assemble_clip_playlist_source(
            plan["slots"],
            [
                {
                    "url": "https://upload.wikimedia.org/wikipedia/commons/test.jpg",
                    "kind": "image",
                    "source": "wikimedia",
                    "asset_id": "w1",
                    "title": "Forest",
                },
                {
                    "url": "https://cdn.pexels.com/videos/clip1-1080p.mp4",
                    "fallback_url": "https://cdn.pexels.com/videos/clip1-720p.mp4",
                    "poster_url": "https://images.pexels.com/videos/clip1.jpg",
                    "kind": "video",
                    "source": "pexels",
                    "asset_id": "c1",
                    "title": "Park Morning",
                    "duration_sec": 62.0,
                    "width": 1920,
                    "height": 1080,
                },
            ],
            60.0,
        )
        self.assertEqual(playlist["mode"], "clip_playlist")
        self.assertEqual(playlist["provider"], "pexels")
        self.assertFalse(playlist["hasAudioTrack"])
        self.assertEqual(len(playlist["clips"]), 1)
        self.assertEqual(playlist["clips"][0]["kind"], "video")
        self.assertEqual(playlist["clips"][0]["startMs"], 0)
        self.assertEqual(playlist["clips"][0]["endMs"], 60000)
        self.assertEqual(playlist["clips"][0]["width"], 1920)
        self.assertEqual(playlist["clips"][0]["height"], 1080)

    def test_server_app_r2_self_hosted_video_contract(self) -> None:
        app_code = (ROOT_DIR / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/api/video/resolve")', app_code)
        self.assertNotIn('/api/media/ai-video-proxy', app_code)
        self.assertIn('"vps_video_storage": part_a_video.is_r2_part_a_hosting_ready()', app_code)
        self.assertIn("host_part_a_video_on_r2", app_code)
        self.assertIn("status_code=410", app_code)
        self.assertNotIn("stream_video_path", app_code)
        self.assertNotIn('arcname="video/partA.mp4"', app_code)
        self.assertIn('updated_manifest["partA"]["videoSource"] = video_meta["video_source"]', app_code)

    def test_transcode_and_host_part_a_video_on_r2_end_to_end(self) -> None:
        import asyncio
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path

        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("ffmpeg/ffprobe not installed")

        class _FakeR2:
            public_base_url = "https://download.opencelst.cv"

            def __init__(self) -> None:
                self.uploaded: dict[str, tuple[bytes, str]] = {}

            def has_public_mirror(self) -> bool:
                return True

            def upload_file(self, key, file_path, content_type="", cache_control=""):
                self.uploaded[key] = (Path(file_path).read_bytes(), content_type)
                return {"ok": True, "key": key, "publicUrl": f"{self.public_base_url}/{key}"}

        with tempfile.TemporaryDirectory(prefix="celst-r2-vid-test-") as td:
            td_path = Path(td)
            src_mp4 = td_path / "source_with_audio.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest",
                    str(src_mp4),
                ],
                check=True,
                capture_output=True,
            )
            out_mp4 = td_path / "hosted.mp4"
            info = asyncio.run(
                part_a_video.transcode_clips_to_muted_720p_mp4(
                    [src_mp4],
                    out_mp4,
                    target_duration_sec=10.5,
                )
            )
            self.assertEqual(info["width"], 1280)
            self.assertEqual(info["height"], 720)
            self.assertEqual(info["vcodec"], "h264")
            self.assertEqual(info["audio_streams"], 0)
            self.assertEqual(info["video_streams"], 1)
            self.assertGreaterEqual(info["duration"], 10.0)
            # Verify faststart (moov atom before mdat atom)
            raw = out_mp4.read_bytes()
            self.assertIn(b"moov", raw)
            self.assertIn(b"mdat", raw)
            self.assertLess(raw.index(b"moov"), raw.index(b"mdat"))

            # Verify host_part_a_video_on_r2 uploads and returns R2-only videoSource
            fake_r2 = _FakeR2()
            with mock.patch.object(part_a_video, "_download_clip_to_file") as mock_dl:
                async def _fake_dl(clip, dest, **_kw):
                    dest.write_bytes(src_mp4.read_bytes())
                    return {"duration": 4.0, "width": 640, "height": 360, "vcodec": "h264", "video_streams": 1, "audio_streams": 1, "url": clip["url"], "size_bytes": src_mp4.stat().st_size}
                mock_dl.side_effect = _fake_dl
                hosted = asyncio.run(
                    part_a_video.host_part_a_video_on_r2(
                        paper_id="test-ai-001",
                        clips=[{"url": "https://external.example.com/clip.mp4", "kind": "video", "source": "coverr"}],
                        target_duration_sec=10.0,
                        r2_client=fake_r2,
                        allow_refetch=False,
                    )
                )
            self.assertEqual(hosted["hosted_url"], "https://download.opencelst.cv/videos/part_a/test-ai-001.mp4")
            self.assertIn("videos/part_a/test-ai-001.mp4", fake_r2.uploaded)
            self.assertEqual(fake_r2.uploaded["videos/part_a/test-ai-001.mp4"][1], "video/mp4")
            vs = hosted["video_source"]
            self.assertEqual(vs["provider"], "r2")
            self.assertEqual(vs["url"], hosted["hosted_url"])
            self.assertEqual(vs["clips"][0]["url"], hosted["hosted_url"])
            self.assertNotIn("external.example.com", json.dumps(vs))

            # Verify strict failure (no silent gradient fallback) when no clips can be downloaded
            with mock.patch.object(part_a_video, "_download_clip_to_file", return_value=None):
                with self.assertRaises(RuntimeError):
                    asyncio.run(
                        part_a_video.host_part_a_video_on_r2(
                            paper_id="test-ai-fail",
                            clips=[{"url": "https://external.example.com/dead.mp4", "kind": "video", "source": "coverr"}],
                            target_duration_sec=10.0,
                            r2_client=fake_r2,
                            allow_refetch=False,
                        )
                    )

    def test_import_real_papers_emits_unified_bilibili_video_source(self) -> None:
        papers_json = WORKSPACE_DIR / "celst" / "data" / "papers.json"
        if not papers_json.exists():
            self.skipTest("celst/data/papers.json not present")
        raw = json.loads(papers_json.read_text(encoding="utf-8"))
        sample = next(p for p in raw["papers"] if p.get("isComplete") and p["id"] == "2025-A")
        manifest, _ = import_real_papers.convert_paper(sample)
        pa = manifest["partA"]
        self.assertEqual(pa["sourceBvid"], "BV1MS4y1673R")
        self.assertEqual(pa["sourceCid"], 32035898100)
        self.assertEqual(pa["sourcePage"], 1)
        vs = pa["videoSource"]
        self.assertEqual(vs["provider"], "bilibili")
        self.assertEqual(vs["mode"], "single_stream")
        self.assertEqual(vs["bvid"], "BV1MS4y1673R")
        self.assertEqual(vs["cid"], 32035898100)
        self.assertGreater(vs["window"]["recordEndMs"], vs["window"]["recordStartMs"])
        self.assertGreater(vs["window"]["listenEndMs"], vs["window"]["listenStartMs"])


class LiveBilibiliProbeTest(unittest.TestCase):
    def test_bilibili_html5_durl_and_no_referrer_206(self) -> None:
        req = urllib.request.Request(
            "https://api.bilibili.com/x/player/playurl"
            "?bvid=BV1MS4y1673R&cid=32035898100&qn=64&fnval=1&platform=html5&high_quality=1",
            headers={
                "User-Agent": video_resolver.DEFAULT_UA,
                "Referer": video_resolver.BILI_REFERER,
            },
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(payload.get("code"), 0)
        durl = payload["data"]["durl"][0]
        result = video_resolver.build_bilibili_result(
            bvid="BV1MS4y1673R",
            cid=32035898100,
            page=1,
            durl_item=durl,
            duration_ms=int(payload["data"].get("timelength") or 0),
            quality=int(payload["data"].get("quality") or 64),
        )
        cdn_req = urllib.request.Request(
            result["url"],
            headers={
                "User-Agent": video_resolver.DEFAULT_UA,
                "Origin": "https://opencelst.cv",
                "Range": "bytes=0-1023",
            },
        )
        with urllib.request.urlopen(cdn_req, timeout=12) as cdn_resp:
            self.assertEqual(cdn_resp.status, 206)
            self.assertIn("video/mp4", cdn_resp.headers.get("Content-Type", ""))
            acao = cdn_resp.headers.get("Access-Control-Allow-Origin", "")
            self.assertIn(acao, ("*", "https://opencelst.cv"))
            self.assertEqual(len(cdn_resp.read()), 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
