#!/usr/bin/env python3
"""配音打包：把一套模拟卷的文字合成英文配音，打包成 .zip 题库包。

输入目录（--in）须包含：
  manifest.json        卷子数据（符合 docs/PAPER_PACK_SPEC.md 规范）
  dialogue_lines.json  Part B 双人对话逐句稿 [{"speaker": "M"|"F", "text": "..."}]

输出：
  papers/<id>.zip  根目录含 manifest.json 与 audio/*.mp3
  papers/index.json      自动追加/更新该卷的索引条目（相对路径）

音色：Part A 旁白固定使用美式 Neural 音色 en-US-AndrewNeural（可通过 PARTA_VOICE=female 切换备选
女声 en-US-AriaNeural，rate=-6%）；Part B/C 使用英音女声 en-GB-SoniaNeural（旁白/李华）、
英音男声 en-GB-RyanNeural（对话男声/提问），语速 rate=-10% 贴合高考语速。
MP3 统一转码 64kbps 单声道，单卷控制在 4MB 以内。
若环境里有 https_proxy/HTTPS_PROXY，会自动经代理连接 edge-tts 服务。

用法：
  python tools/tts_packager.py --in work/celst-ai-001 --topic "校园环保"
"""
import argparse
import asyncio
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

import edge_tts

PARTA_VOICE_MALE = "en-US-AndrewNeural"
PARTA_VOICE_FEMALE = "en-US-AriaNeural"
PARTA_VOICES = {
    "male": PARTA_VOICE_MALE,
    "female": PARTA_VOICE_FEMALE,
}
PARTA_RATE = "-6%"
VOICE_F = "en-GB-SoniaNeural"
VOICE_M = "en-GB-RyanNeural"
RATE = "-10%"
LOUDNORM_FILTER = "loudnorm=I=-11:TP=-1.0:LRA=7"


def resolve_part_a_voice():
    raw = os.environ.get("PARTA_VOICE", "").strip()
    if not raw:
        return PARTA_VOICE_MALE
    lower = raw.lower()
    return PARTA_VOICES.get(lower, raw)


def proxy():
    return os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or None


_EDGE_VOICE_FALLBACKS = {
    "en-US-AndrewNeural": ("en-US-AndrewNeural", "en-US-AndrewNeural", "en-US-AriaNeural", "en-US-GuyNeural"),
    "en-US-AriaNeural": ("en-US-AriaNeural", "en-US-AriaNeural", "en-US-AndrewNeural", "en-US-JennyNeural"),
    "en-GB-SoniaNeural": ("en-GB-SoniaNeural", "en-GB-SoniaNeural", "en-GB-LibbyNeural", "en-US-AriaNeural"),
    "en-GB-RyanNeural": ("en-GB-RyanNeural", "en-GB-RyanNeural", "en-GB-ThomasNeural", "en-US-AndrewNeural"),
}
_EDGE_RETRY_BACKOFFS = (0.8, 1.5, 2.5)


def prosody_for_sentence(text, base_rate=RATE):
    """Subtle expressive pitch/rate variations so TTS reads naturally instead of flat."""
    s = (text or "").strip()
    base_pct = 0
    if isinstance(base_rate, str) and base_rate.endswith("%"):
        try:
            base_pct = int(base_rate[:-1])
        except ValueError:
            base_pct = 0
    if s.endswith("?"):
        return f"{base_pct - 2:+d}%", "+4Hz"
    if s.endswith("!"):
        return f"{base_pct + 2:+d}%", "+3Hz"
    words = len(s.split())
    if words >= 18:
        return f"{base_pct - 2:+d}%", "-1Hz"
    if words <= 6:
        return f"{base_pct + 1:+d}%", "+2Hz"
    return f"{base_pct:+d}%", "+0Hz"


async def synth(text, voice, out_path, rate=RATE, timeout=30.0):
    attempts = _EDGE_VOICE_FALLBACKS.get(voice, (voice, voice, voice))
    eff_rate, eff_pitch = prosody_for_sentence(text, base_rate=rate)
    last_err = None
    for idx, candidate_voice in enumerate(attempts):
        try:
            try:
                communicate = edge_tts.Communicate(
                    text, candidate_voice, rate=eff_rate, pitch=eff_pitch, proxy=proxy()
                )
            except TypeError:
                communicate = edge_tts.Communicate(
                    text, candidate_voice, rate=eff_rate, proxy=proxy()
                )
            await asyncio.wait_for(communicate.save(out_path), timeout=timeout)
            if not os.path.isfile(out_path) or os.path.getsize(out_path) <= 0:
                raise RuntimeError("edge-tts produced empty audio")
            return
        except Exception as exc:
            last_err = exc
            if idx < len(attempts) - 1:
                delay = _EDGE_RETRY_BACKOFFS[min(idx, len(_EDGE_RETRY_BACKOFFS) - 1)]
                await asyncio.sleep(delay)
    raise last_err


def run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def probe_duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        text=True,
    ).strip()
    return max(0.1, float(out))


def to_mono_64k_raw(src, dst):
    """Transcode to mono 24kHz 64kbps without loudnorm (for intermediate dialogue lines)."""
    run(["ffmpeg", "-y", "-i", src, "-ac", "1", "-ar", "24000", "-b:a", "64k", dst])


def to_mono_64k(src, dst):
    run(["ffmpeg", "-y", "-i", src, "-af", LOUDNORM_FILTER, "-ac", "1", "-ar", "24000", "-b:a", "64k", dst])


def normalize_part_c_audio(src, dst, min_sec=55.0, max_sec=105.0):
    """Keeps Part C story audio at natural Gaokao pace (55~105s for ~185-210 words) with loud mastering."""
    dur = probe_duration(src)
    if dur > max_sec:
        speed = min(1.22, dur / max_sec)
        af = f"atempo={speed:.4f},{LOUDNORM_FILTER}"
        run(["ffmpeg", "-y", "-i", src, "-af", af, "-ac", "1", "-ar", "24000", "-b:a", "64k", dst])
    elif dur < min_sec:
        pad = min_sec - dur
        af = f"{LOUDNORM_FILTER},apad=pad_dur={pad:.3f}"
        run(["ffmpeg", "-y", "-i", src, "-af", af, "-t", f"{min_sec:.3f}",
             "-ac", "1", "-ar", "24000", "-b:a", "64k", dst])
    else:
        to_mono_64k(src, dst)


def concat_with_silence(parts, dst, tmpdir):
    """parts: mp3 路径列表，句间插入 0.5 秒静音后合并并做响度提升。"""
    silence = os.path.join(tmpdir, "silence.mp3")
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
         "-t", "0.5", "-ac", "1", "-b:a", "64k", silence])
    list_path = os.path.join(tmpdir, "concat.txt")
    with open(list_path, "w", encoding="utf-8") as f:
        for i, p in enumerate(parts):
            if i:
                f.write(f"file '{silence}'\n")
            f.write(f"file '{os.path.abspath(p)}'\n")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
         "-af", LOUDNORM_FILTER, "-ac", "1", "-ar", "24000", "-b:a", "64k", dst])


async def build_audio(manifest, dialogue_lines, out_root, tmpdir, section="full", skip_part_a_audio=False):
    part_a_voice = resolve_part_a_voice()
    include_a = section in ("full", "part_a") and not skip_part_a_audio
    include_b = section in ("full", "part_b")
    include_c = section in ("full", "part_c")

    part_a_rel = ((manifest.get("partA") or {}).get("modelAudio") or "media/partA/audio.mp3").strip()
    dialogue_rel = ((manifest.get("partB") or {}).get("dialogueAudio") or "media/partB/dialogue.mp3").strip()
    story_rel = ((manifest.get("partC") or {}).get("storyAudio") or "media/partC/story.mp3").strip()

    jobs = []  # (text, voice, rate, 相对路径)
    if include_a:
        jobs.append((manifest["partA"]["text"], part_a_voice, PARTA_RATE, part_a_rel))
    if include_b:
        for i, q in enumerate(manifest["partB"]["threeQuestions"], 1):
            rel = (q.get("computerReplyAudio") or f"media/partB/reply{i}.mp3").strip()
            jobs.append((q["computerReplyTranscript"], VOICE_M, RATE, rel))
        for i, q in enumerate(manifest["partB"]["fiveAnswers"], 1):
            rel = (q.get("questionAudio") or f"media/partB/question{i}.mp3").strip()
            jobs.append((q["questionEn"], VOICE_M, RATE, rel))
    if include_c:
        jobs.append((manifest["partC"]["storyTranscript"], VOICE_F, RATE, story_rel))

    active_dialogue_lines = dialogue_lines if include_b else []
    sem = asyncio.Semaphore(4)
    total_ops = max(1, len(jobs) + len(active_dialogue_lines) + len(jobs) + len(active_dialogue_lines) + (2 if include_b else 1))
    done_ops = 0

    def _emit_progress(label):
        nonlocal done_ops
        done_ops = min(total_ops, done_ops + 1)
        print(f"PROGRESS {done_ops}/{total_ops} {label}", flush=True)

    async def _synth_bounded(text, voice, out_path, label, rate=RATE):
        async with sem:
            await synth(text, voice, out_path, rate=rate)
            _emit_progress(label)

    async def _synth_part_a_natural(text, voice, out_path, label, rate=PARTA_RATE):
        async with sem:
            from pathlib import Path
            import sys
            _repo_root = str(Path(__file__).resolve().parent.parent)
            if _repo_root not in sys.path:
                sys.path.insert(0, _repo_root)
            from server import lightweight_tts as _lw
            sentences = _lw._split_sentences(text)
            if len(sentences) <= 1:
                await synth(text, voice, out_path, rate=rate)
            else:
                buf = bytearray(_lw._SILENT_MP3_FRAME_24K_48K_MONO * 10)
                for s_idx, sent in enumerate(sentences):
                    seg_path = f"{out_path}.s{s_idx}.mp3"
                    eff_rate, _ = _lw._part_a_prosody_for_sentence(sent, base_rate=rate)
                    await synth(sent, voice, seg_path, rate=eff_rate)
                    with open(seg_path, "rb") as _sf:
                        buf.extend(_sf.read())
                    if s_idx + 1 < len(sentences):
                        gap_frames = 44 if sent.endswith(("?", "!")) else 38
                        buf.extend(_lw._SILENT_MP3_FRAME_24K_48K_MONO * gap_frames)
                buf.extend(_lw._SILENT_MP3_FRAME_24K_48K_MONO * 15)
                with open(out_path, "wb") as _fh:
                    _fh.write(buf)
            _emit_progress(label)

    synth_tasks = []
    job_raws = []
    for idx, (text, voice, rate, rel) in enumerate(jobs):
        raw = os.path.join(tmpdir, f"raw_{idx}.mp3")
        job_raws.append((raw, voice, rel))
        if include_a and rel == part_a_rel:
            synth_tasks.append(_synth_part_a_natural(text, voice, raw, f"已合成配音 {rel}", rate=rate))
        elif (include_b and rel.startswith("media/partB/reply")) or (include_c and rel == story_rel):
            synth_tasks.append(_synth_part_a_natural(text, voice, raw, f"已合成配音 {rel}", rate=rate))
        else:
            synth_tasks.append(_synth_bounded(text, voice, raw, f"已合成配音 {rel}", rate=rate))

    line_raws = []
    for i, line in enumerate(active_dialogue_lines):
        voice = VOICE_M if line["speaker"] == "M" else VOICE_F
        raw = os.path.join(tmpdir, f"line_{i}.mp3")
        line_raws.append((i, raw))
        synth_tasks.append(_synth_bounded(line["text"], voice, raw, f"已合成对话句 {i + 1}/{len(active_dialogue_lines)}"))

    await asyncio.gather(*synth_tasks)

    built_files = []
    for raw, voice, rel in job_raws:
        out_mp3 = os.path.join(out_root, rel)
        os.makedirs(os.path.dirname(out_mp3), exist_ok=True)
        if include_c and rel == story_rel:
            normalize_part_c_audio(raw, out_mp3)
        else:
            to_mono_64k(raw, out_mp3)
        built_files.append((out_mp3, rel))
        print(f"  配音完成 {rel} ({voice})", flush=True)
        _emit_progress(f"已转码 {rel}")

    if include_b:
        # Part B 双人对话：逐句转码（仅在 concat_with_silence 中执行一次 loudnorm）
        line_files = []
        for i, raw in line_raws:
            mono = os.path.join(tmpdir, f"line_{i}_mono.mp3")
            to_mono_64k_raw(raw, mono)
            line_files.append(mono)
            _emit_progress(f"已转码对话句 {i + 1}/{len(line_raws)}")
        dialogue_out = os.path.join(out_root, dialogue_rel)
        os.makedirs(os.path.dirname(dialogue_out), exist_ok=True)
        concat_with_silence(line_files, dialogue_out, tmpdir)
        built_files.append((dialogue_out, dialogue_rel))
        print(f"  配音完成 {dialogue_rel}", flush=True)
        _emit_progress("已拼接 Part B 双人对话")
    return built_files, total_ops


def update_index(papers_dir, manifest, topic):
    index_path = os.path.join(papers_dir, "index.json")
    index = []
    if os.path.exists(index_path):
        with open(index_path, encoding="utf-8") as f:
            index = json.load(f)
    entry = {
        "id": manifest["id"],
        "title": manifest["title"],
        "url": f"papers/{manifest['id']}.zip",
        "topic": topic,
        "createdAt": datetime.date.today().isoformat(),
    }
    index = [e for e in index if e.get("id") != manifest["id"]] + [entry]
    index.sort(key=lambda e: e["id"])
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    print(f"  已更新 {index_path}")


def main():
    ap = argparse.ArgumentParser(description="合成配音并打包 .zip")
    ap.add_argument("--in", required=True, dest="in_dir",
                    help="含 manifest.json 与 dialogue_lines.json 的目录")
    ap.add_argument("--topic", required=True, help='主题，例如 "校园环保"（写入 index.json）')
    ap.add_argument("--papers-dir", default="papers", help="题库包输出目录，默认 papers")
    ap.add_argument(
        "--section",
        default="full",
        choices=("full", "part_a", "part_b", "part_c"),
        help="打包板块：full（全卷，默认）| part_a | part_b | part_c",
    )
    ap.add_argument(
        "--skip-part-a-audio",
        action="store_true",
        help="跳过合成 Part A 音频（供已独立合成 media/partA/audio.mp3 的流水线复用）",
    )
    args = ap.parse_args()

    with open(os.path.join(args.in_dir, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    dialogue_path = os.path.join(args.in_dir, "dialogue_lines.json")
    if args.section in ("full", "part_b") or os.path.exists(dialogue_path):
        with open(dialogue_path, encoding="utf-8") as f:
            dialogue_lines = json.load(f)
    else:
        dialogue_lines = []

    if not shutil.which("ffmpeg"):
        print("错误：找不到 ffmpeg，请先安装", file=sys.stderr)
        return 2

    os.makedirs(args.papers_dir, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="celst-tts-")
    try:
        out_root = os.path.join(tmpdir, "pack")
        os.makedirs(out_root, exist_ok=True)
        print(f"正在为 {manifest['id']} ({args.section}) 合成配音……", flush=True)
        built_files, total_ops = asyncio.run(
            build_audio(
                manifest,
                dialogue_lines,
                out_root,
                tmpdir,
                section=args.section,
                skip_part_a_audio=bool(args.skip_part_a_audio),
            )
        )

        zip_path = os.path.join(args.papers_dir, f"{manifest['id']}.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(os.path.join(args.in_dir, "manifest.json"), "manifest.json")
            for abs_path, arcname in sorted(built_files, key=lambda item: item[1]):
                z.write(abs_path, arcname)
        print(f"PROGRESS {total_ops}/{total_ops} 已打包题包音频", flush=True)
        size_mb = os.path.getsize(zip_path) / 1024 / 1024
        print(f"已打包 {zip_path}（{size_mb:.2f} MB）", flush=True)
        update_index(args.papers_dir, manifest, args.topic)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
