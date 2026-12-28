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
        self.assertTrue(info["version"])
        self.assertEqual(
            set(info["modules"]),
            {"pcm", "crypto", "avatar", "rate_limit", "pack", "fonts"},
        )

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


if __name__ == "__main__":
    unittest.main()
