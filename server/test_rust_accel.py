#!/usr/bin/env python3
"""Parity and safety tests between Rust native accelerator and pure-Python fallbacks."""
from __future__ import annotations

import base64
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT_DIR / "tools"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from server import rust_accel  # noqa: E402


def _make_sample_zip(path: Path, *, title: str = "Parity Test") -> None:
    manifest = {
        "schemaVersion": 3,
        "id": "parity-001",
        "title": title,
        "partA": {
            "modelAudio": "media/partA/audio.mp3",
            "text": "Hello world this is a simple reading aloud passage.",
        },
        "partB": {
            "scenarioZh": "你是李华",
            "dialogueAudio": "media/partB/dialogue.mp3",
            "threeQuestions": [
                {
                    "promptZh": f"q{i}",
                    "computerReplyTranscript": f"a{i}",
                    "computerReplyAudio": f"media/partB/r{i}.mp3",
                }
                for i in range(1, 4)
            ],
            "fiveAnswers": [
                {"questionEn": f"Q{i}?", "questionAudio": f"media/partB/q{i}.mp3"}
                for i in range(1, 6)
            ],
        },
        "partC": {
            "storyHintZh": "故事梗概",
            "keywords": [{"en": "book", "zh": "书"}],
            "storyAudio": "media/partC/story.mp3",
            "storyTranscript": "Tom read a good book yesterday.",
            "keyPoints": ["Tom read a book"],
        },
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        for idx, name in enumerate(
            [
                "media/partA/audio.mp3",
                "media/partB/dialogue.mp3",
                "media/partB/r1.mp3",
                "media/partB/r2.mp3",
                "media/partB/r3.mp3",
                "media/partB/q1.mp3",
                "media/partB/q2.mp3",
                "media/partB/q3.mp3",
                "media/partB/q4.mp3",
                "media/partB/q5.mp3",
                "media/partC/story.mp3",
            ]
        ):
            z.writestr(name, bytes([(idx * 17 + j) % 256 for j in range(2048)]))


@unittest.skipUnless(
    rust_accel.HAS_RUST_NATIVE and os.environ.get("OPENCELST_DISABLE_RUST", "") != "1",
    "Rust native extension not active",
)
class RustAccelParityTests(unittest.TestCase):
    def test_rust_native_loaded_with_all_modules(self) -> None:
        info = rust_accel.rust_health_info()
        self.assertTrue(info["enabled"])
        self.assertEqual(info["version"], "0.2.0")
        self.assertEqual(
            set(info["modules"]),
            {
                "pcm",
                "crypto",
                "avatar",
                "rate_limit",
                "pack",
                "fonts",
                "captcha",
                "risk",
                "signing",
                "text_ops",
                "cache",
                "mail",
                "brand",
                "metrics",
            },
        )
        self.assertIn("build", info)
        self.assertIn("stats", info)
        self.assertIn("captcha", info["stats"])

    def test_pcm_decode_rms_split_and_frames(self) -> None:
        R = rust_accel.RUST
        from server import xf_proxy

        raw = bytes(range(256)) * 10
        b64 = base64.b64encode(raw).decode("ascii")
        b64_ws = f" \n {b64[:50]}\t\r\n{b64[50:]}  "
        self.assertEqual(R.decode_pcm_b64(b64_ws, len(raw)), raw)
        with self.assertRaisesRegex(ValueError, "too_large"):
            R.decode_pcm_b64(b64, len(raw) - 1)
        with self.assertRaisesRegex(ValueError, "invalid_b64"):
            R.decode_pcm_b64("!!!bad!!!", 1024)

        # Synthesize 120s PCM with quiet valleys
        pcm = bytearray(120 * 32000)
        for i in range(0, len(pcm), 2):
            sec = i / 32000.0
            amp = 200 if (45.0 < sec < 45.5 or 95.0 < sec < 95.5) else 8000
            struct.pack_into("<h", pcm, i, int(amp * math.sin(i * 0.05)))
        pcm_bytes = bytes(pcm)

        # RMS parity
        self.assertAlmostEqual(
            R.compute_rms_level(pcm_bytes[:6400]),
            self._py_rms_level(pcm_bytes[:6400]),
            places=12,
        )

        # Split parity
        rs_segs = R.split_pcm_by_silence(pcm_bytes, 42, 55)
        self.assertEqual(b"".join(rs_segs), pcm_bytes)
        self.assertGreaterEqual(len(rs_segs), 3)
        for seg in rs_segs:
            self.assertEqual(len(seg) % 2, 0)
            self.assertLessEqual(len(seg), 55 * 32000)

        # Format English ISE text parity
        for cat, txt in [
            ("read_word", "apple, (fruit)"),
            ("read_chapter", "Hello [Tom]—world!"),
            ("read_chapter", "“It’s” fine (note) [x]"),
        ]:
            self.assertEqual(
                R.format_english_ise_text(cat, txt),
                xf_proxy.format_english_ise_text(cat, txt),
            )

        # Frame builders JSON validity & structure
        ise_frames = R.build_ise_audio_frames(raw, 500)
        parsed_ise = [json.loads(f) for f in ise_frames]
        self.assertEqual(parsed_ise[0]["business"]["aus"], 1)
        self.assertEqual(parsed_ise[-1]["business"]["aus"], 4)
        self.assertEqual(parsed_ise[-1]["data"]["status"], 2)

        iat_frames = R.build_iat_audio_frames('app"id', raw, 500)
        parsed_iat = [json.loads(f) for f in iat_frames]
        self.assertEqual(parsed_iat[0]["common"]["app_id"], 'app"id')
        self.assertEqual(parsed_iat[0]["business"]["vad_eos"], 5000)
        self.assertEqual(parsed_iat[0]["data"]["status"], 0)
        self.assertEqual(parsed_iat[-1]["data"]["status"], 2)

    @staticmethod
    def _py_rms_level(pcm_slice: bytes) -> float:
        sample_count = len(pcm_slice) // 2
        if sample_count <= 0:
            return 0.0
        samples = struct.unpack_from(f"<{sample_count}h", pcm_slice, 0)
        sum_sq = sum((s / 32768.0) ** 2 for s in samples)
        rms = math.sqrt(sum_sq / sample_count)
        dbfs = 20.0 * math.log10(rms + 1e-6)
        return max(0.0, min(1.0, (dbfs + 55.0) / 49.0))

    def test_argon2id_and_scrypt_compat_and_pow(self) -> None:
        from server import auth_core

        h = auth_core.hash_password("OpenCELST!2026")
        self.assertTrue(h.startswith("$argon2id$v=19$m=19456,t=2,p=1$"))
        self.assertTrue(auth_core.verify_password("OpenCELST!2026", h))
        self.assertFalse(auth_core.verify_password("wrong-pass", h))

        # Verify argon2-cffi cross-compatibility if installed
        try:
            from argon2 import PasswordHasher

            ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)
            self.assertTrue(ph.verify(h, "OpenCELST!2026"))
            py_hash = ph.hash("CrossCheck#9")
            self.assertTrue(auth_core.verify_password("CrossCheck#9", py_hash))
        except ImportError:
            pass

        # Verify legacy scrypt hash still works
        import hashlib, secrets

        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(b"Legacy!Pass", salt=salt, n=2**14, r=8, p=1, dklen=32)
        scrypt_h = (
            "scrypt$16384$8$1$"
            + base64.b64encode(salt).decode("ascii")
            + "$"
            + base64.b64encode(dk).decode("ascii")
        )
        self.assertTrue(auth_core.verify_password("Legacy!Pass", scrypt_h))

        # PoW solve/verify + replay guard
        guard = auth_core.ChallengeReplayGuard()
        ch = auth_core.issue_challenge("parity-secret", difficulty=12)
        nonce = auth_core.solve_challenge(ch["challenge"], 12)
        self.assertTrue(auth_core.verify_challenge("parity-secret", ch["challenge"], nonce, replay_guard=guard))
        # Replay rejected
        self.assertFalse(auth_core.verify_challenge("parity-secret", ch["challenge"], nonce, replay_guard=guard))

    def test_avatar_sanitize_exif_orientation_and_errors(self) -> None:
        from PIL import Image
        from server import auth_core

        # Create 200x100 RGB image where top half is red and bottom half is blue,
        # save with EXIF Orientation=6 (rotate 90 CW -> 100x200).
        img = Image.new("RGB", (200, 100), (255, 0, 0))
        for y in range(50, 100):
            for x in range(200):
                img.putpixel((x, y), (0, 0, 255))
        exif = img.getexif()
        exif[274] = 6  # Orientation: Rotate 90 CW
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif, quality=95)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        out_png, ext = auth_core.sanitize_avatar_bytes(b64)
        self.assertEqual(ext, ".png")
        dec = Image.open(io.BytesIO(out_png))
        self.assertEqual(dec.size, (256, 256))
        self.assertEqual(len(dec.getexif()), 0)  # EXIF stripped
        # After 90 CW rotation, bottom half (blue) moved to the left side.
        left_px = dec.getpixel((10, 128))
        right_px = dec.getpixel((245, 128))
        self.assertGreater(left_px[2], left_px[0])  # blue on left
        self.assertGreater(right_px[0], right_px[2])  # red on right

        # WebP input
        webp_buf = io.BytesIO()
        Image.new("RGBA", (120, 120), (10, 200, 50, 180)).save(webp_buf, format="WEBP")
        out_webp, ext_w = auth_core.sanitize_avatar_bytes(base64.b64encode(webp_buf.getvalue()).decode("ascii"))
        self.assertEqual(ext_w, ".png")
        dec_w = Image.open(io.BytesIO(out_webp))
        self.assertEqual(dec_w.size, (256, 256))
        self.assertEqual(dec_w.mode, "RGBA")

        # >2MB rejected
        big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * (2 * 1024 * 1024)).decode("ascii")
        with self.assertRaisesRegex(auth_core.AuthError, "2 MB"):
            auth_core.sanitize_avatar_bytes(big)

    def test_sliding_window_limiter_parity(self) -> None:
        from server import auth_core

        lim = auth_core.SlidingWindowLimiter(2, 10.0)
        self.assertTrue(lim.hit("u1", now=100.0))
        self.assertTrue(lim.hit("u1", now=102.0))
        self.assertFalse(lim.hit("u1", now=105.0))
        self.assertEqual(lim.retry_after("u1", now=105.0), 5)
        lim.release_last("u1")
        self.assertTrue(lim.hit("u1", now=105.0))
        self.assertTrue(lim.hit("u1", now=110.0))
        lim.clear()
        self.assertEqual(lim.retry_after("u1", now=110.0), 0)

    def test_zip_validate_and_raw_repack_and_font_coverage(self) -> None:
        import check_font_coverage
        import validate_pack

        R = rust_accel.RUST
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.zip"
            dst = Path(td) / "dst.zip"
            _make_sample_zip(src)
            self.assertEqual(validate_pack.validate(str(src)), [])

            with zipfile.ZipFile(src, "r") as z:
                m = json.loads(z.read("manifest.json").decode("utf-8"))
                orig_story = z.read("media/partC/story.mp3")
            m["title"] = "Updated Parity Title"
            R.repack_zip_with_overrides(
                str(src),
                str(dst),
                ["manifest.json"],
                [("manifest.json", json.dumps(m).encode("utf-8"))],
                [],
            )
            self.assertEqual(validate_pack.validate(str(dst)), [])
            with zipfile.ZipFile(dst, "r") as z2:
                self.assertEqual(z2.read("media/partC/story.mp3"), orig_story)
                self.assertEqual(
                    json.loads(z2.read("manifest.json").decode("utf-8"))["title"],
                    "Updated Parity Title",
                )

        # Font coverage exact parity with Python implementation
        rs_total, rs_bmp = R.verify_font_coverage(str(ROOT_DIR))
        py_bitmap = check_font_coverage.load_coverage_bitmap(ROOT_DIR / "assets" / "fonts" / "core_coverage.bin")
        py_cmaps = check_font_coverage.load_font_cmaps(ROOT_DIR)
        self.assertEqual(rs_bmp, len(py_bitmap))
        if py_cmaps is not None:
            self.assertEqual(rs_total, len(py_cmaps))

    def test_captcha_slider_and_risk_parity(self) -> None:
        import datetime as _dt
        from server import auth_core, auth_security

        R = rust_accel.RUST
        t0 = 1_760_000_000
        cap = auth_security.issue_graphic_captcha("sec", dark=True, current_ts=t0)
        raw_png = base64.b64decode(cap["image_b64"])
        self.assertTrue(raw_png.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack(">II", raw_png[16:24])
        self.assertEqual((w, h), (156, 52))

        code = "M9P2"
        ans = auth_security._hmac_hex("sec", f"cap-ans:{t0}:abcd1234:{code}", 24)
        sig = auth_security._hmac_hex("sec", f"cap-tok:{t0}.abcd1234.{ans}", 24)
        tok = f"cap.{t0}.abcd1234.{ans}.{sig}"
        guard = auth_core.ChallengeReplayGuard()
        self.assertEqual(
            auth_security.verify_graphic_captcha("sec", tok, "m9p2", replay_guard=guard, current_ts=t0 + 5),
            (True, ""),
        )
        ok_dup, err_dup = auth_security.verify_graphic_captcha(
            "sec", tok, "M9P2", replay_guard=guard, current_ts=t0 + 6
        )
        self.assertFalse(ok_dup)
        self.assertIn("已使用", err_dup)

        # Slider parity
        ch = auth_security.issue_human_challenge("hv", "ip1", purpose="register", current_ts=t0)
        trail = [[round(i * 45.0, 1), round(ch["target_ratio"] * (i / 10.0), 4)] for i in range(11)]
        g_ch = auth_core.ChallengeReplayGuard()
        g_tok = auth_core.ChallengeReplayGuard()
        ok_s, err_s, hv_pass = auth_security.verify_human_slider(
            "hv",
            "ip1",
            ch["hv_token"],
            position=ch["target_ratio"],
            duration_ms=450,
            trail=trail,
            challenge_replay_guard=g_ch,
            current_ts=t0 + 2,
        )
        self.assertTrue(ok_s, err_s)
        self.assertTrue(
            auth_security.verify_human_token(
                "hv", "ip1", hv_pass or "", expected_purpose="register", replay_guard=g_tok, current_ts=t0 + 3
            )
        )
        self.assertFalse(
            auth_security.verify_human_token(
                "hv", "ip1", hv_pass or "", expected_purpose="register", replay_guard=g_tok, current_ts=t0 + 4
            )
        )

        # Risk engine IPv4/IPv6 + behavior
        eng = auth_security.AuthRiskEngine()
        ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/605"
        r1 = eng.evaluate(
            "2001:db8::10",
            "ip6",
            {"User-Agent": ua},
            env={"AUTH_RISK_IP_BLOCKLIST": "2001:db8::/32"},
            now=100.0,
        )
        self.assertTrue(r1.is_risk_ip)
        self.assertIn("ip_blocklist", r1.reasons)
        self.assertEqual(r1.level, "high")

        eng.record_login_failure("ipf", "Alice", now=100.0)
        eng.record_login_failure("ipf", "alice", now=110.0)
        r2 = eng.evaluate("8.8.8.8", "ipf", {"User-Agent": ua}, account_key="ALICE", env={}, now=120.0)
        self.assertTrue(r2.is_behavioral_anomaly)
        self.assertIn("login_failures", r2.reasons)

        # Verify MD5 & exact XF/WBI signing parity
        import email.utils, hashlib, hmac as _hmac, urllib.parse
        from server import video_resolver, xf_proxy

        self.assertEqual(R.md5_hex(b"abc"), hashlib.md5(b"abc").hexdigest())
        dt = _dt.datetime(2026, 12, 28, 5, 30, 0, tzinfo=_dt.timezone.utc)
        ts = int(dt.timestamp())
        date_str = email.utils.format_datetime(dt, usegmt=True)
        sig_origin = f"host: ise-api.xfyun.cn\ndate: {date_str}\nGET /v2/open-ise HTTP/1.1"
        sig_b64 = base64.b64encode(_hmac.new(b"sec123", sig_origin.encode(), hashlib.sha256).digest()).decode()
        auth_b64 = base64.b64encode(
            f'api_key="key123", algorithm="hmac-sha256", headers="host date request-line", signature="{sig_b64}"'.encode()
        ).decode()
        expected_url = "wss://ise-api.xfyun.cn/v2/open-ise?" + urllib.parse.urlencode(
            {"authorization": auth_b64, "date": date_str, "host": "ise-api.xfyun.cn"}
        )
        self.assertEqual(
            xf_proxy.build_xf_signed_url("ise-api.xfyun.cn", "/v2/open-ise", "key123", "sec123", now_utc=dt),
            expected_url,
        )

        # WBI signing exact match
        img_k = "7cd084941338484aae1ad9425b84077c"
        sub_k = "4932caff0ff746eab6f01bf08b70ac45"
        mixin = "".join((img_k + sub_k)[i] for i in video_resolver.MIXIN_KEY_ENC_TAB)[:32]
        py_signed = {"bvid": "BV1xx411c7mD", "note": "a b", "wts": ts}
        py_signed = {k: "".join(c for c in str(v) if c not in "!'()*") for k, v in sorted(py_signed.items())}
        py_signed["w_rid"] = hashlib.md5((urllib.parse.urlencode(py_signed) + mixin).encode()).hexdigest()
        rs_signed = video_resolver.sign_wbi_params({"bvid": "BV1xx411c7mD", "note": "a!'()* b"}, img_k, sub_k, ts)
        self.assertEqual(rs_signed, py_signed)

    def test_text_ops_cache_mail_and_brand_parity(self) -> None:
        import ai_paper_generator, apply_brand_icons, stamp_web_bundle
        from PIL import Image
        from server import community_core, llm_failover, mail_router, paper_job_store, video_resolver

        R = rust_accel.RUST
        # text_ops
        dirty = "err Bearer mytok key=abc&token=def sk-1234567890 AIzaSy1234567890 customsec"
        clean = llm_failover.sanitize_error_text(dirty, ("customsec",))
        for leak in ("mytok", "abc", "def", "sk-1234567890", "AIzaSy1234567890", "customsec"):
            self.assertNotIn(leak, clean)
        parsed = ai_paper_generator.extract_json('<think>x</think>```json\n{"a": "say "hi" ok", "n": 2}\n```')
        self.assertEqual(parsed["n"], 2)
        self.assertEqual(community_core.classify_commit("feat(papers): add 2026-D")["category"], "papers")
        self.assertIsNone(community_core.classify_commit("chore(ci): noop"))
        self.assertEqual(community_core.extract_ticket_ids("OC-ABCD2345 OC-ABCD2345"), ["OC-ABCD2345"])
        self.assertEqual(community_core.neutralize_markdown("@bob #9 gh-4 <i>"), "@\u200bbob #\u200b9 gh\u200b-4 &lt;i&gt;")
        self.assertEqual(
            community_core.summarize_user_agent(
                "Mozilla/5.0 (Linux; Android 10; K) Chrome/131.0.0.0",
                {"sec-ch-ua-platform": '"Android"', "sec-ch-ua-platform-version": '"16.0.0"'},
            ),
            "Android 16 · Chrome 131",
        )
        self.assertEqual(
            paper_job_store._compute_progress(
                [{"key": "video_clips", "status": "done", "progress": 1.0}], "running", 0, "full"
            ),
            15,
        )

        # TTLCache & KeyRotator
        cache = video_resolver.TTLCache(max_size=2, default_ttl_sec=60.0)
        cache.set("k1", {"v": 1})
        cache.set("k2", {"v": 2})
        self.assertEqual(cache.get("k1"), {"v": 1})
        cache.set("k3", {"v": 3})
        self.assertIsNone(cache.get("k2"))
        self.assertEqual(cache.get("k3"), {"v": 3})

        rot = llm_failover.KeyRotator(cooldown_sec=30.0)
        self.assertEqual(rot.ordered_keys(["a", "b", "c"], now=1.0), ["a", "b", "c"])
        rot.mark_quota_cooldown("b", now=2.0)
        self.assertTrue(rot.is_cooling_down("b", now=10.0))
        self.assertNotIn("b", rot.ordered_keys(["a", "b", "c"], now=10.0))

        # Mail UTC & classify
        self.assertEqual(mail_router.classify_http_failure(429, "monthly limit exceeded", {}, now=1766900000.0)[0], "quota_monthly")
        self.assertEqual(mail_router.classify_http_failure(402, "no credits", {}, now=1766900000.0)[0], "quota_daily")
        k_rl, u_rl = mail_router.classify_http_failure(429, "too many requests", {"Retry-After": "40"}, now=1766900000.0)
        self.assertEqual((k_rl, u_rl), ("rate_limit", 1766900040.0))
        self.assertEqual(mail_router.classify_http_failure(401, "invalid api key", {}, now=1766900000.0)[0], "auth")

        # Brand image ops & streaming SHA-256
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        for y in range(16, 48):
            for x in range(16, 48):
                img.putpixel((x, y), (0, 122, 255, 255))
        sil = apply_brand_icons.build_monochrome_silhouette(img)
        self.assertEqual(sil.size, (32, 32))
        fitted = apply_brand_icons.fit_centered(img, 128, 0.75)
        self.assertEqual(fitted.size, (128, 128))
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "main.dart.js"
            f.write_bytes(b"abc")
            self.assertEqual(
                stamp_web_bundle.compute_web_token(Path(td), 9),
                "b9-ba7816bf",
            )
            self.assertEqual(
                R.compute_sha256_file_hex(str(f)),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )


if __name__ == "__main__":
    unittest.main()
