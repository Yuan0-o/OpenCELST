#!/usr/bin/env python3
"""Deep edge-case tests for server/rust_accel.py and all 14 native Rust modules."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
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

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server import rust_accel  # noqa: E402


class RustAccelToggleTests(unittest.TestCase):
    def test_disable_rust_env_toggle_and_restore(self) -> None:
        orig_env = os.environ.get("OPENCELST_DISABLE_RUST")
        try:
            os.environ["OPENCELST_DISABLE_RUST"] = "1"
            self.assertFalse(rust_accel.reload_rust_native())
            self.assertFalse(rust_accel.HAS_RUST_NATIVE)
            info_off = rust_accel.rust_health_info()
            self.assertFalse(info_off["enabled"])
            self.assertIsNone(info_off["version"])
        finally:
            if orig_env is None:
                os.environ.pop("OPENCELST_DISABLE_RUST", None)
            else:
                os.environ["OPENCELST_DISABLE_RUST"] = orig_env
            rust_accel.reload_rust_native()


@unittest.skipUnless(
    rust_accel.HAS_RUST_NATIVE and os.environ.get("OPENCELST_DISABLE_RUST", "") != "1",
    "Rust native extension not active",
)
class RustAccelEdgeTests(unittest.TestCase):
    @property
    def R(self):
        return rust_accel.RUST

    def test_pcm_edge_cases(self) -> None:
        R = self.R
        self.assertEqual(R.compute_rms_level(b""), 0.0)
        self.assertEqual(R.compute_rms_level(b"\x01"), 0.0)
        self.assertEqual(R.compute_rms_level(b"\x00" * 3200), 0.0)
        full_scale = struct.pack("<" + "h" * 1000, *([32000 if i % 2 == 0 else -32000 for i in range(1000)]))
        self.assertGreater(R.compute_rms_level(full_scale), 0.9)

        # Empty and short PCM splitting
        self.assertEqual(R.split_pcm_by_silence(b"", 42, 55), [b""])
        short_pcm = b"\x00" * 6400
        self.assertEqual(R.split_pcm_by_silence(short_pcm, 42, 55), [short_pcm])

        # Single-chunk ISE & IAT frames (data frame + explicit EOS frame)
        ise_one = [json.loads(f) for f in R.build_ise_audio_frames(b"\x01\x02\x03\x04", 1024)]
        self.assertEqual(len(ise_one), 2)
        self.assertEqual(ise_one[0]["business"]["aus"], 1)
        self.assertEqual(ise_one[0]["data"]["status"], 1)
        self.assertEqual(ise_one[1]["business"]["aus"], 4)
        self.assertEqual(ise_one[1]["data"]["status"], 2)
        self.assertEqual(ise_one[1]["data"]["data"], "")

        single_frame = json.loads(R.build_ise_audio_frame(2, 1, b"\x00\x01"))
        self.assertEqual(single_frame["business"]["aus"], 2)
        self.assertEqual(single_frame["data"]["status"], 1)

        iat_one = [json.loads(f) for f in R.build_iat_audio_frames('a"b\\c', b"\x01\x02\x03\x04", 1024)]
        self.assertEqual(len(iat_one), 2)
        self.assertEqual(iat_one[0]["common"]["app_id"], 'a"b\\c')
        self.assertEqual(iat_one[0]["data"]["status"], 0)
        self.assertEqual(iat_one[1]["data"]["status"], 2)
        self.assertEqual(iat_one[1]["data"]["audio"], "")

    def test_crypto_and_replay_guard_edges(self) -> None:
        R = self.R
        self.assertEqual(R.leading_zero_bits(b""), 0)
        self.assertEqual(R.leading_zero_bits(b"\x80"), 0)
        self.assertEqual(R.leading_zero_bits(b"\x01"), 7)
        self.assertEqual(R.leading_zero_bits(b"\x00\x00\x01"), 23)
        self.assertEqual(R.leading_zero_bits(b"\xff"), 0)

        h = R.hash_access_key("secret-key-123", "pepper-x")
        self.assertTrue(R.verify_access_key("secret-key-123", h, "pepper-x"))
        self.assertFalse(R.verify_access_key("wrong-key", h, "pepper-x"))
        self.assertFalse(R.verify_access_key("secret-key-123", h, "other-pepper"))

        ip1 = R.hash_community_ip("203.0.113.10", "pep-a")
        ip2 = R.hash_community_ip("203.0.113.10", "pep-a")
        ip3 = R.hash_community_ip("203.0.113.10", "pep-b")
        self.assertEqual(ip1, ip2)
        self.assertNotEqual(ip1, ip3)

        body = b'{"action":"push"}'
        sig = "sha256=" + hmac.new(b"hook-sec", body, hashlib.sha256).hexdigest()
        self.assertTrue(R.verify_github_signature("hook-sec", body, sig))
        self.assertFalse(R.verify_github_signature("hook-sec", body, "sha256=" + "0" * 64))
        self.assertFalse(R.verify_github_signature("hook-sec", body, sig.removeprefix("sha256=")))

        guard = R.RustChallengeReplayGuard()
        self.assertFalse(guard.is_used("tok1", 100))
        self.assertTrue(guard.mark_if_unused("tok1", 150, 100))
        self.assertTrue(guard.is_used("tok1", 120))
        self.assertFalse(guard.mark_if_unused("tok1", 150, 120))
        # Expired entry reports unused via is_used while mark_if_unused still rejects until compaction
        self.assertFalse(guard.is_used("tok1", 151))
        self.assertFalse(guard.mark_if_unused("tok1", 200, 151))
        self.assertTrue(guard.mark_if_unused("tok2", 200, 151))

    def test_captcha_slider_and_risk_edges(self) -> None:
        R = self.R
        # Ambiguous chars excluded
        for _ in range(20):
            code = R.generate_captcha_code(6)
            self.assertEqual(len(code), 6)
            for amb in "0O1Il":
                self.assertNotIn(amb, code)

        # Graphic captcha negative paths
        t0 = 1_760_000_000
        tok, _, _, _ = R.issue_graphic_captcha("sec", False, t0)
        guard = R.RustChallengeReplayGuard()
        self.assertFalse(R.verify_graphic_captcha("sec", "malformed", "ABCD", t0, guard, False)[0])
        self.assertFalse(R.verify_graphic_captcha("sec", tok + "x", "ABCD", t0, guard, False)[0])
        self.assertFalse(R.verify_graphic_captcha("sec", tok, "ABCD", t0 + 3600, guard, False)[0])

        # Consume exact matching token manually & test replay
        ans = hmac.new(b"sec", f"cap-ans:{t0}:abcd1234:K7M4".encode(), hashlib.sha256).hexdigest()[:24]
        sig = hmac.new(b"sec", f"cap-tok:{t0}.abcd1234.{ans}".encode(), hashlib.sha256).hexdigest()[:24]
        known_tok = f"cap.{t0}.abcd1234.{ans}.{sig}"
        self.assertFalse(R.verify_graphic_captcha("sec", known_tok, "WRONG", t0 + 5, guard, True)[0])
        # After a wrong attempt with consume_on_success=True, even the right answer is rejected on the same guard
        fresh_guard = R.RustChallengeReplayGuard()
        self.assertTrue(R.verify_graphic_captcha("sec", known_tok, "k7m4", t0 + 5, fresh_guard, False)[0])
        self.assertTrue(R.consume_graphic_captcha("sec", known_tok, fresh_guard, t0 + 5))
        self.assertFalse(R.consume_graphic_captcha("sec", known_tok, fresh_guard, t0 + 6))

        # Slider negative paths
        hv_tok, target, _, _, _, _ = R.issue_human_challenge("hv", "ip1", "login", t0)
        trail = [(round(i * 45.0, 1), round(target * (i / 10.0), 4)) for i in range(11)]
        # Wrong position
        self.assertFalse(R.verify_human_slider("hv", "ip1", hv_tok, 0.01, 500, trail, t0 + 1, None)[0])
        # Too fast
        self.assertFalse(R.verify_human_slider("hv", "ip1", hv_tok, target, 10, trail, t0 + 1, None)[0])
        # Empty trail
        self.assertFalse(R.verify_human_slider("hv", "ip1", hv_tok, target, 500, [], t0 + 1, None)[0])
        # IP mismatch
        self.assertFalse(R.verify_human_slider("hv", "ip2", hv_tok, target, 500, trail, t0 + 1, None)[0])
        # Expired
        self.assertFalse(R.verify_human_slider("hv", "ip1", hv_tok, target, 500, trail, t0 + 3600, None)[0])

        # Risk engine: bot UA, datacenter ASN, multi-hop XFF, velocity, logout
        eng = R.RustAuthRiskEngine(1000)
        res_bot = eng.evaluate(
            "198.51.100.1",
            "h_bot",
            [("User-Agent", "curl/8.5.0"), ("CF-IPASN", "14061"), ("X-Forwarded-For", "1.1.1.1, 2.2.2.2, 3.3.3.3, 4.4.4.4")],
            "login",
            "",
            "",
            100.0,
            [],
            None,
        )
        # evaluate returns (score, level, require_captcha, reasons, is_risk_ip, is_behavioral_anomaly, hint)
        score, level, require_captcha, reasons, is_risk_ip, _is_beh, _hint = res_bot
        self.assertGreater(score, 0)
        self.assertEqual(level, "high")
        self.assertTrue(require_captcha)
        self.assertTrue(is_risk_ip)
        self.assertIn("datacenter_asn", reasons)
        self.assertIn("suspicious_ua", reasons)
        eng.record_logout("h_bot", "u1", 101.0)
        eng.record_auth_velocity("h_bot", 102.0)
        eng.record_reset_failure("h_bot", 103.0)
        eng.record_login_success("h_bot", "u1", True, "alice", 104.0)
        eng.clear()

    def test_text_ops_validators_cache_rotator_mail_pack_brand(self) -> None:
        R = self.R
        # Text ops
        self.assertEqual(R.count_english_words(""), 0)
        self.assertEqual(R.count_english_words("Hello, world! 你好 don't well-known."), 4)
        self.assertEqual(R.strip_thinking_tags("a<think>x</think>b<think>y</think>c"), "abc")
        self.assertEqual(R.strip_thinking_tags("keep<think>unclosed"), "keep")
        self.assertEqual(json.loads(R.extract_json_str('prefix ```json\n{"k":[1,2]}\n``` suffix')), {"k": [1, 2]})
        with self.assertRaises(ValueError):
            R.extract_json_str("no json here at all")

        parsed = R.parse_conventional("feat(auth)!: drop legacy token")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed[0], "feat")
        self.assertEqual(parsed[1], ["auth"])
        self.assertTrue(parsed[2])
        self.assertIsNone(R.parse_conventional("just a random commit"))

        lines = R.parse_dialogue_lines("M: Hello Mary.\nW: Hi Tom!")
        self.assertEqual(lines, [("M", "Hello Mary."), ("F", "Hi Tom!")])

        self.assertTrue(R.is_quota_error(429, "quota exceeded"))
        self.assertTrue(R.is_model_unavailable_error(404, "model not found"))
        self.assertTrue(R.is_model_api_off_error(403, "", [("X-Model-API", "switched-off")]))
        self.assertFalse(R.is_model_api_off_error(403, "plain forbidden", []))

        # Video ID validators
        self.assertEqual(R.validate_bvid("BV1xx411c7mD"), "BV1xx411c7mD")
        self.assertEqual(R.validate_youtube_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        for bad_bv in ("", "av123", "BV123", "BV1xx411c7mD!"):
            with self.assertRaises(ValueError, msg=bad_bv):
                R.validate_bvid(bad_bv)
        for bad_yt in ("", "short", "a" * 12, "bad/id12345"):
            with self.assertRaises(ValueError, msg=bad_yt):
                R.validate_youtube_id(bad_yt)

        # RustTTLCache
        cache = R.RustTTLCache(2, 10.0)
        cache.set("k1", 1, None, 100.0)
        cache.set("k2", 2, 5.0, 100.0)
        self.assertEqual(len(cache), 2)
        self.assertIsNone(cache.get("k2", 106.0))
        self.assertEqual(cache.get("k1", 106.0), 1)
        cache.set("k3", 3, None, 107.0)
        cache.set("k4", 4, None, 108.0)
        self.assertEqual(len(cache), 2)
        cache.clear()
        self.assertEqual(len(cache), 0)

        # RustKeyRotator & RustXfKeyRotator
        rot = R.RustKeyRotator(30.0)
        rot.mark_cooldown("a", 10.0, 100.0)
        self.assertTrue(rot.is_cooling_down("a", 105.0))
        self.assertFalse(rot.is_cooling_down("a", 111.0))
        rot.mark_cooldown("a", 50.0, 200.0)
        rot.mark_cooldown("b", 50.0, 200.0)
        # When all keys cooling, ordered_keys returns empty list until cooldown expires
        self.assertEqual(rot.ordered_keys(["a", "b"], 205.0), [])
        self.assertEqual(rot.ordered_keys(["a", "b"], 260.0), ["a", "b"])
        rot.reset()

        xf_rot = R.RustXfKeyRotator()
        self.assertEqual(xf_rot.next_available_index(["app1", "app2"], 100.0), 0)
        xf_rot.mark_error("app1", 11200, 100.0, 100)
        self.assertEqual(xf_rot.next_available_index(["app1", "app2"], 105.0), 1)
        xf_rot.reset()

        # Mail UTC rollover (Dec->Jan, leap Feb, non-leap Feb)
        dec_ts = dt.datetime(2026, 12, 31, 23, 30, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(
            dt.datetime.fromtimestamp(R.next_utc_day_ts(dec_ts), tz=dt.timezone.utc),
            dt.datetime(2027, 1, 1, 0, 0, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(
            dt.datetime.fromtimestamp(R.next_utc_month_ts(dec_ts), tz=dt.timezone.utc),
            dt.datetime(2027, 1, 1, 0, 0, tzinfo=dt.timezone.utc),
        )
        feb_leap = dt.datetime(2024, 2, 10, 12, 0, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(
            dt.datetime.fromtimestamp(R.next_utc_month_ts(feb_leap), tz=dt.timezone.utc),
            dt.datetime(2024, 3, 1, 0, 0, tzinfo=dt.timezone.utc),
        )

        # Zip pack negative paths
        with tempfile.TemporaryDirectory() as td:
            corrupt = Path(td) / "corrupt.zip"
            corrupt.write_bytes(b"not a zip file")
            self.assertTrue(len(R.validate_zip_pack(str(corrupt))) > 0)

            no_manifest = Path(td) / "noman.zip"
            with zipfile.ZipFile(no_manifest, "w") as z:
                z.writestr("hello.txt", "world")
            self.assertTrue(len(R.validate_zip_pack(str(no_manifest))) > 0)

            trav = Path(td) / "trav.zip"
            with zipfile.ZipFile(trav, "w") as z:
                z.writestr("manifest.json", "{}")
                z.writestr("../evil.mp3", b"x")
            self.assertTrue(len(R.validate_zip_pack(str(trav))) > 0)

            # Brand image helpers: tiny inner mark rejected by flood-fill ratio guard; larger mark accepted
            from PIL import Image

            small_logo = Path(td) / "small_logo.png"
            s_img = Image.new("RGBA", (64, 64), (255, 255, 255, 255))
            for y in range(20, 44):
                for x in range(20, 44):
                    s_img.putpixel((x, y), (0, 122, 255, 255))
            s_img.save(small_logo)
            with self.assertRaisesRegex(ValueError, "flood-fill ratio"):
                R.extract_transparent_logo_rgba(str(small_logo), 64)

            logo_p = Path(td) / "logo.png"
            img = Image.new("RGBA", (64, 64), (255, 255, 255, 255))
            for y in range(10, 54):
                for x in range(10, 54):
                    img.putpixel((x, y), (0, 122, 255, 255))
            img.save(logo_p)
            rgba, w, h, ratio = R.extract_transparent_logo_rgba(str(logo_p), 64)
            self.assertEqual((w, h), (64, 64))
            self.assertGreater(ratio, 0.0)
            self.assertEqual(len(rgba), 64 * 64 * 4)

            empty_rgba = b"\x00" * (16 * 16 * 4)
            fitted = R.fit_centered_rgba(empty_rgba, 16, 16, 32, 0.8, (0, 0, 0, 0), True)
            self.assertEqual(len(fitted), 32 * 32 * 4)


if __name__ == "__main__":
    unittest.main()
