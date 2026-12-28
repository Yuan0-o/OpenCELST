#!/usr/bin/env python3
"""Build, install, test, and benchmark the OpenCELST Rust acceleration workspace."""
from __future__ import annotations

import argparse
import base64
import io
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
RUST_DIR = ROOT_DIR / "rust"
MANIFEST_PATH = RUST_DIR / "Cargo.toml"
SERVER_DIR = ROOT_DIR / "server"


def _cargo_bin() -> str:
    found = shutil.which("cargo")
    if found:
        return found
    candidate = Path.home() / ".cargo" / "bin" / "cargo"
    if candidate.is_file():
        return str(candidate)
    raise FileNotFoundError("cargo not found on PATH or in ~/.cargo/bin")


def _install_native_lib(target_dir: Path) -> Path:
    candidates = [
        (target_dir / "libopencelst_native.so", SERVER_DIR / "opencelst_native.abi3.so"),
        (target_dir / "opencelst_native.dll", SERVER_DIR / "opencelst_native.pyd"),
        (target_dir / "libopencelst_native.dylib", SERVER_DIR / "opencelst_native.abi3.so"),
    ]
    for src, dst in candidates:
        if src.is_file():
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            shutil.copy2(str(src), str(tmp))
            os.chmod(tmp, 0o755)
            os.replace(str(tmp), str(dst))
            print(f"[rust build OK] installed {dst.relative_to(ROOT_DIR)} ({dst.stat().st_size:,} bytes)")
            return dst
    raise FileNotFoundError(f"Built native library not found in {target_dir}")


def _smoke_test_import() -> None:
    env = dict(os.environ)
    env.pop("OPENCELST_DISABLE_RUST", None)
    code = (
        "import sys; sys.path.insert(0, '.'); "
        "from server import rust_accel; "
        "assert rust_accel.HAS_RUST_NATIVE, 'HAS_RUST_NATIVE is False'; "
        "print('[smoke OK]', rust_accel.rust_health_info())"
    )
    subprocess.run([sys.executable, "-c", code], cwd=str(ROOT_DIR), env=env, check=True)


def _run_bench() -> None:
    sys.path.insert(0, str(ROOT_DIR))
    sys.path.insert(0, str(ROOT_DIR / "tools"))

    os.environ["OPENCELST_DISABLE_RUST"] = "1"
    from server import rust_accel
    rust_accel.reload_rust_native()
    from server import auth_core as py_auth
    from server import auth_security as py_sec
    from server import llm_failover as py_llm
    from server import mail_router as py_mail
    from server import video_resolver as py_vid
    from server import xf_proxy as py_xf
    import ai_paper_generator as py_apg
    import apply_brand_icons as py_abi
    import check_font_coverage as py_cov

    # Prepare benchmark inputs
    pcm_120s = bytearray(120 * 32000)
    for i in range(0, len(pcm_120s), 2):
        sec = i / 32000.0
        amp = 200 if (45.0 < sec < 45.5 or 95.0 < sec < 95.5) else 8000
        struct.pack_into("<h", pcm_120s, i, int(amp * math.sin(i * 0.05)))
    pcm_bytes = bytes(pcm_120s)
    pcm_b64 = base64.b64encode(pcm_bytes).decode("ascii")

    from PIL import Image
    img = Image.new("RGB", (1024, 768), color=(64, 128, 220))
    av_buf = io.BytesIO()
    img.save(av_buf, format="JPEG", quality=90)
    av_b64 = base64.b64encode(av_buf.getvalue()).decode("ascii")

    ch = py_auth.issue_challenge("bench-secret", difficulty=16)
    ch_tok = ch["challenge"]

    # Sample zip for validate benchmark
    tmp_dir = Path(tempfile.mkdtemp(prefix="oc-bench-"))
    try:
        sample_zip = tmp_dir / "sample.zip"
        import json
        manifest = {
            "schemaVersion": 3,
            "id": "bench-001",
            "title": "Bench Paper",
            "partA": {"modelAudio": "media/partA/audio.mp3", "text": "Hello world this is a test."},
            "partB": {
                "scenarioZh": "测试",
                "dialogueAudio": "media/partB/d.mp3",
                "threeQuestions": [
                    {"promptZh": f"q{i}", "computerReplyTranscript": f"a{i}", "computerReplyAudio": f"media/partB/r{i}.mp3"}
                    for i in range(1, 4)
                ],
                "fiveAnswers": [
                    {"questionEn": f"Q{i}?", "questionAudio": f"media/partB/q{i}.mp3"}
                    for i in range(1, 6)
                ],
            },
            "partC": {
                "storyHintZh": "梗概",
                "keywords": [{"en": "book", "zh": "书"}],
                "storyAudio": "media/partC/story.mp3",
                "storyTranscript": "Tom read a book yesterday.",
                "keyPoints": ["Tom read a book"],
            },
        }
        with zipfile.ZipFile(sample_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
            dummy = b"\x42" * 4096
            for name in [
                "media/partA/audio.mp3",
                "media/partB/d.mp3",
                "media/partB/r1.mp3",
                "media/partB/r2.mp3",
                "media/partB/r3.mp3",
                "media/partB/q1.mp3",
                "media/partB/q2.mp3",
                "media/partB/q3.mp3",
                "media/partB/q4.mp3",
                "media/partB/q5.mp3",
                "media/partC/story.mp3",
            ]:
                z.writestr(name, dummy)

        def timed(fn, rounds=3):
            best = float("inf")
            for _ in range(rounds):
                t0 = time.perf_counter()
                fn()
                best = min(best, (time.perf_counter() - t0) * 1000.0)
            return best

        # Pure Python baselines
        def py_b64_decode():
            cleaned = re.sub(r"\s+", "", pcm_b64)
            return base64.b64decode(cleaned, validate=True)

        def py_split():
            return py_xf.split_pcm_by_silence(pcm_bytes)

        def py_frames():
            chunks = py_xf._chunk_pcm(pcm_bytes)
            return [py_xf.build_ise_audio_frame(1 if i == 0 else 2, 1, c) for i, c in enumerate(chunks)]

        def py_avatar():
            return py_auth.sanitize_avatar_bytes(av_b64)

        def py_pow():
            return py_auth.solve_challenge(ch_tok, 16)

        py_lim = py_auth.SlidingWindowLimiter(1000, 60.0)

        def py_limiter():
            py_lim.clear()
            for i in range(100_000):
                py_lim.hit(f"ip:{i % 2000}", now=1000.0 + i * 0.0001)

        def py_font():
            return py_cov.verify_font_coverage(ROOT_DIR)

        import validate_pack as py_vp

        def py_validate():
            for _ in range(50):
                py_vp.validate(str(sample_zip))

        py_risk = py_sec.AuthRiskEngine()
        risk_hdrs = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/605",
            "CF-IPASN": "14061",
            "X-Forwarded-For": "1.1.1.1, 8.8.8.8, 9.9.9.9",
        }
        risk_hdr_pairs = list(risk_hdrs.items())
        wbi_params = {"bvid": "BV1xx411c7mD", "cid": "123456", "qn": "64"}
        wbi_pairs = list(wbi_params.items())
        dirty_err = "HTTP 401 Bearer secret-tok-12345 key=abcdef&token=xyz sk-1234567890 AIzaSy1234567890"
        raw_llm_json = '<think>planning...</think>```json\n{"partA": {"text": "He said "hello" loudly."}, "ok": true}\n```'
        brand_src_img = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        for _y in range(96, 416):
            for _x in range(96, 416):
                brand_src_img.putpixel((_x, _y), (10, 120, 240, 255))
        brand_src_bytes = brand_src_img.tobytes()

        py_results = {
            "decode_pcm_b64 (120s, 5.1MB b64)": timed(py_b64_decode),
            "split_pcm_by_silence (120s, 3.84MB)": timed(py_split),
            "build_ise_audio_frames (1000 frames)": timed(py_frames),
            "sanitize_avatar_bytes (1024x768->256)": timed(py_avatar),
            "solve_challenge (diff=16)": timed(py_pow),
            "SlidingWindowLimiter (100k hits)": timed(py_limiter, rounds=2),
            "validate_pack (50x zip)": timed(py_validate, rounds=2),
            "check_font_coverage (repo)": timed(py_font, rounds=2),
            "captcha_png (20x 156x52)": timed(lambda: [py_sec.render_graphic_captcha_png("K7M4", dark=False) for _ in range(20)], rounds=2),
            "risk_evaluate (500x)": timed(lambda: [py_risk.evaluate("198.51.100.42", "h1", risk_hdrs, now=100.0, env={}) for _ in range(500)], rounds=2),
            "wbi_sign_params (1000x)": timed(lambda: [py_vid.sign_wbi_params(wbi_params, "7cd084941338484aae1ad9425b84077c", "4932caff0ff746eab6f01bf08b70ac45", 1766900000) for _ in range(1000)], rounds=2),
            "extract_json (200x think+repair)": timed(lambda: [py_apg.extract_json(raw_llm_json) for _ in range(200)], rounds=2),
            "sanitize_error (1000x)": timed(lambda: [py_llm.sanitize_error_text(dirty_err, ("custom",)) for _ in range(1000)], rounds=2),
            "mail_classify_failure (2000x)": timed(lambda: [py_mail.classify_http_failure(429, "daily quota exceeded", {}, now=1766900000.0) for _ in range(2000)], rounds=2),
            "brand_fit_centered (5x 512->256)": timed(lambda: [py_abi.fit_centered(brand_src_img, 256, 0.8) for _ in range(5)], rounds=2),
        }

        # Enable Rust
        os.environ.pop("OPENCELST_DISABLE_RUST", None)
        rust_accel.reload_rust_native()
        assert rust_accel.HAS_RUST_NATIVE and rust_accel.RUST is not None
        R = rust_accel.RUST

        rs_lim = R.RustSlidingWindowLimiter(1000, 60.0)
        rs_risk = R.RustAuthRiskEngine(12000)

        def rs_limiter():
            rs_lim.clear()
            for i in range(100_000):
                rs_lim.hit(f"ip:{i % 2000}", 1000.0 + i * 0.0001)

        rs_results = {
            "decode_pcm_b64 (120s, 5.1MB b64)": timed(lambda: R.decode_pcm_b64(pcm_b64, 12 * 1024 * 1024)),
            "split_pcm_by_silence (120s, 3.84MB)": timed(lambda: R.split_pcm_by_silence(pcm_bytes, 42, 55)),
            "build_ise_audio_frames (1000 frames)": timed(lambda: R.build_ise_audio_frames(pcm_bytes, 3840)),
            "sanitize_avatar_bytes (1024x768->256)": timed(lambda: R.sanitize_avatar_bytes(av_b64)),
            "solve_challenge (diff=16)": timed(lambda: R.solve_challenge(ch_tok, 16)),
            "SlidingWindowLimiter (100k hits)": timed(rs_limiter, rounds=2),
            "validate_pack (50x zip)": timed(lambda: R.validate_zip_packs_parallel([str(sample_zip)] * 50), rounds=2),
            "check_font_coverage (repo)": timed(lambda: R.verify_font_coverage(str(ROOT_DIR)), rounds=2),
            "captcha_png (20x 156x52)": timed(lambda: [R.render_graphic_captcha_png("K7M4", False, 156, 52) for _ in range(20)], rounds=2),
            "risk_evaluate (500x)": timed(lambda: [rs_risk.evaluate("198.51.100.42", "h1", risk_hdr_pairs, "login", "", "", 100.0, [], None) for _ in range(500)], rounds=2),
            "wbi_sign_params (1000x)": timed(lambda: [R.sign_wbi_params(wbi_pairs, "7cd084941338484aae1ad9425b84077c", "4932caff0ff746eab6f01bf08b70ac45", 1766900000) for _ in range(1000)], rounds=2),
            "extract_json (200x think+repair)": timed(lambda: [R.extract_json_str(raw_llm_json) for _ in range(200)], rounds=2),
            "sanitize_error (1000x)": timed(lambda: [R.sanitize_error_text(dirty_err, ["custom"], 300, True) for _ in range(1000)], rounds=2),
            "mail_classify_failure (2000x)": timed(lambda: [R.classify_http_failure(429, "daily quota exceeded", "", 120, 300, 1800, 1766900000.0) for _ in range(2000)], rounds=2),
            "brand_fit_centered (5x 512->256)": timed(lambda: [R.fit_centered_rgba(brand_src_bytes, 512, 512, 256, 0.8, (0, 0, 0, 0), True) for _ in range(5)], rounds=2),
        }

        print("\n=== OpenCELST Python vs Rust Benchmark (best-of-N) ===")
        print(f"{'Workload':<40} {'Python ms':>10} {'Rust ms':>10} {'Speedup':>9}")
        print("-" * 73)
        for name, py_ms in py_results.items():
            rs_ms = rs_results[name]
            speedup = py_ms / rs_ms if rs_ms > 0 else float("inf")
            print(f"{name:<40} {py_ms:10.2f} {rs_ms:10.2f} {speedup:8.2f}x")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build OpenCELST Rust native extension and CLI")
    ap.add_argument("--native-only", action="store_true", help="Only build opencelst-native cdylib")
    ap.add_argument("--debug", action="store_true", help="Build debug profile instead of release")
    ap.add_argument("--test", action="store_true", help="Run cargo test before building")
    ap.add_argument("--bench", action="store_true", help="Run Python vs Rust benchmark after installing")
    args = ap.parse_args()

    cargo = _cargo_bin()
    if args.test:
        subprocess.run([cargo, "test", "--manifest-path", str(MANIFEST_PATH)], check=True)

    cmd = [cargo, "build", "--manifest-path", str(MANIFEST_PATH)]
    if not args.debug:
        cmd.append("--release")
    if args.native_only:
        cmd.extend(["-p", "opencelst-native"])

    print("[rust build]", " ".join(cmd))
    subprocess.run(cmd, check=True)

    profile = "debug" if args.debug else "release"
    _install_native_lib(RUST_DIR / "target" / profile)
    _smoke_test_import()

    if args.bench:
        _run_bench()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
