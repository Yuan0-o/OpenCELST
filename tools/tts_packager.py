#!/usr/bin/env python3
"""配音打包：把一套模拟卷的文字合成英文配音，打包成 .zip 题库包。

输入目录（--in）须包含：
  manifest.json        卷子数据（docs/FRIEND_TASK.md 2.1 Schema）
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


async def synth(text, voice, out_path, rate=RATE):
    last_err = None
    for attempt in range(3):
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate, proxy=proxy())
            await communicate.save(out_path)
            return
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                await asyncio.sleep(0.8)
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


async def build_audio(manifest, dialogue_lines, audio_dir, tmpdir):
    part_a_voice = resolve_part_a_voice()
    jobs = []  # (text, voice, rate, 目标文件名)

    jobs.append((manifest["partA"]["text"], part_a_voice, PARTA_RATE, "partA.mp3"))
    for i, q in enumerate(manifest["partB"]["threeQuestions"], 1):
        jobs.append((q["computerReplyTranscript"], VOICE_M, RATE, f"partB_reply{i}.mp3"))
    for i, q in enumerate(manifest["partB"]["fiveAnswers"], 1):
        jobs.append((q["questionEn"], VOICE_M, RATE, f"partB_q{i}.mp3"))
    jobs.append((manifest["partC"]["storyTranscript"], VOICE_F, RATE, "partC_story.mp3"))

    for text, voice, rate, name in jobs:
        raw = os.path.join(tmpdir, "raw_" + name)
        await synth(text, voice, raw, rate=rate)
        out_mp3 = os.path.join(audio_dir, name)
        if name == "partC_story.mp3":
            normalize_part_c_audio(raw, out_mp3)
        else:
            to_mono_64k(raw, out_mp3)
        print(f"  配音完成 audio/{name} ({voice})")

    # Part B 双人对话：逐句合成（男女声交替）后句间 0.5 秒静音合并
    line_files = []
    for i, line in enumerate(dialogue_lines):
        voice = VOICE_M if line["speaker"] == "M" else VOICE_F
        raw = os.path.join(tmpdir, f"line_{i}.mp3")
        await synth(line["text"], voice, raw)
        mono = os.path.join(tmpdir, f"line_{i}_mono.mp3")
        to_mono_64k(raw, mono)
        line_files.append(mono)
    concat_with_silence(line_files, os.path.join(audio_dir, "partB_dialogue.mp3"), tmpdir)
    print("  配音完成 audio/partB_dialogue.mp3")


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
    args = ap.parse_args()

    with open(os.path.join(args.in_dir, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    with open(os.path.join(args.in_dir, "dialogue_lines.json"), encoding="utf-8") as f:
        dialogue_lines = json.load(f)

    if not shutil.which("ffmpeg"):
        print("错误：找不到 ffmpeg，请先安装", file=sys.stderr)
        return 2

    os.makedirs(args.papers_dir, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="celst-tts-")
    try:
        audio_dir = os.path.join(tmpdir, "audio")
        os.makedirs(audio_dir)
        print(f"正在为 {manifest['id']} 合成配音……")
        asyncio.run(build_audio(manifest, dialogue_lines, audio_dir, tmpdir))

        zip_path = os.path.join(args.papers_dir, f"{manifest['id']}.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(os.path.join(args.in_dir, "manifest.json"), "manifest.json")
            for name in sorted(os.listdir(audio_dir)):
                z.write(os.path.join(audio_dir, name), f"audio/{name}")
        size_mb = os.path.getsize(zip_path) / 1024 / 1024
        print(f"已打包 {zip_path}（{size_mb:.2f} MB）")
        update_index(args.papers_dir, manifest, args.topic)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
