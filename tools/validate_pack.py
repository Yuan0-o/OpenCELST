#!/usr/bin/env python3
"""校验 .celst.zip 题库包是否符合 docs/FRIEND_TASK.md 的对接契约。

检查项：
  - zip 可正常解压且根目录包含 manifest.json
  - partB.threeQuestions 长度 == 3、partB.fiveAnswers 长度 == 5
  - manifest.json 引用的每一个 audio/*.mp3 在 zip 中真实存在且 > 1KB
  - partA.text 不包含括号 ( ) [ ]

全部通过退出码 0，否则打印明确错误并返回非 0。

用法：
  python tools/validate_pack.py papers/celst-ai-001.celst.zip [更多题包...]
"""
import json
import re
import sys
import zipfile


def referenced_audio(manifest):
    paths = [manifest["partA"]["modelAudio"],
             manifest["partB"]["dialogueAudio"],
             manifest["partC"]["storyAudio"]]
    paths += [q["computerReplyAudio"] for q in manifest["partB"]["threeQuestions"]]
    paths += [q["questionAudio"] for q in manifest["partB"]["fiveAnswers"]]
    return paths


def validate(path):
    errors = []
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, FileNotFoundError) as e:
        return [f"无法打开 zip：{e}"]
    names = {info.filename: info.file_size for info in z.infolist()}

    if "manifest.json" not in names:
        return ["zip 根目录缺少 manifest.json"]
    try:
        manifest = json.loads(z.read("manifest.json").decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return [f"manifest.json 解析失败：{e}"]

    if not str(manifest.get("id", "")).strip():
        errors.append("manifest.json 缺少 id")
    if not str(manifest.get("title", "")).strip():
        errors.append("manifest.json 缺少 title")

    part_a = manifest.get("partA", {})
    part_b = manifest.get("partB", {})
    part_c = manifest.get("partC", {})

    if not str(part_a.get("text", "")).strip():
        errors.append("partA.text 不能为空")
    if not str(part_b.get("scenarioZh", "")).strip():
        errors.append("partB.scenarioZh 不能为空")

    three_qs = part_b.get("threeQuestions", [])
    if len(three_qs) != 3:
        errors.append(f"threeQuestions 应为 3 题，实际 {len(three_qs)} 题")
    else:
        for idx, q in enumerate(three_qs, 1):
            if not str(q.get("promptZh", "")).strip():
                errors.append(f"threeQuestions[{idx}] 缺少 promptZh")
            if not str(q.get("computerReplyTranscript", "")).strip():
                errors.append(f"threeQuestions[{idx}] 缺少 computerReplyTranscript")

    five_ans = part_b.get("fiveAnswers", [])
    if len(five_ans) != 5:
        errors.append(f"fiveAnswers 应为 5 题，实际 {len(five_ans)} 题")
    else:
        for idx, q in enumerate(five_ans, 1):
            if not str(q.get("questionEn", "")).strip():
                errors.append(f"fiveAnswers[{idx}] 缺少 questionEn")

    if not str(part_c.get("storyHintZh", "")).strip():
        errors.append("partC.storyHintZh 不能为空")
    if not isinstance(part_c.get("keywords"), list) or not part_c.get("keywords"):
        errors.append("partC.keywords 不能为空")
    if not str(part_c.get("storyTranscript", "")).strip():
        errors.append("partC.storyTranscript 不能为空")
    elif re.search(r"[()\[\]]", part_c.get("storyTranscript", "")):
        errors.append("partC.storyTranscript 包含括号 ( ) [ ]")
    if not isinstance(part_c.get("keyPoints"), list) or not part_c.get("keyPoints"):
        errors.append("partC.keyPoints 不能为空")

    try:
        for audio in referenced_audio(manifest):
            if audio not in names:
                errors.append(f"缺少音频文件 {audio}")
            elif names[audio] <= 1024:
                errors.append(f"音频文件 {audio} 过小（{names[audio]} 字节，须 > 1KB）")
    except KeyError as e:
        errors.append(f"manifest.json 缺少字段 {e}")

    if re.search(r"[()\[\]]", part_a.get("text", "")):
        errors.append("partA.text 包含括号 ( ) [ ]")

    video_asset = part_a.get("videoAsset")
    if video_asset:
        if video_asset not in names:
            errors.append(f"缺少视频文件 {video_asset}")
        elif names[video_asset] <= 10240:
            errors.append(f"视频文件 {video_asset} 过小（{names[video_asset]} 字节，须 > 10KB）")

    subtitles = part_a.get("subtitles")
    if subtitles is not None:
        if not isinstance(subtitles, list):
            errors.append("partA.subtitles 须为数组")
        else:
            for idx, cue in enumerate(subtitles, 1):
                if not isinstance(cue, dict):
                    errors.append(f"partA.subtitles[{idx}] 须为对象")
                    continue
                s_ms = cue.get("startMs")
                e_ms = cue.get("endMs")
                txt = str(cue.get("text", "")).strip()
                if not isinstance(s_ms, (int, float)) or not isinstance(e_ms, (int, float)) or s_ms < 0 or e_ms < s_ms:
                    errors.append(f"partA.subtitles[{idx}] 时间轴非法 ({s_ms}..{e_ms})")
                if not txt:
                    errors.append(f"partA.subtitles[{idx}] text 为空")

    vt = part_a.get("videoTimeline")
    if vt is not None:
        if not isinstance(vt, dict):
            errors.append("partA.videoTimeline 须为对象")
        else:
            for k in ("listenStartSec", "listenEndSec", "recStartSec", "recEndSec"):
                v = vt.get(k)
                if not isinstance(v, (int, float)) or v < 0:
                    errors.append(f"partA.videoTimeline.{k} 非法 ({v})")
            if (
                isinstance(vt.get("listenStartSec"), (int, float))
                and isinstance(vt.get("listenEndSec"), (int, float))
                and vt["listenEndSec"] <= vt["listenStartSec"]
            ):
                errors.append("partA.videoTimeline.listenEndSec 须大于 listenStartSec")
            if (
                isinstance(vt.get("recStartSec"), (int, float))
                and isinstance(vt.get("recEndSec"), (int, float))
                and vt["recEndSec"] <= vt["recStartSec"]
            ):
                errors.append("partA.videoTimeline.recEndSec 须大于 recStartSec")

    vs = part_a.get("videoSource")
    if vs is not None:
        if not isinstance(vs, dict):
            errors.append("partA.videoSource 须为对象")
        else:
            if not str(vs.get("provider", "")).strip():
                errors.append("partA.videoSource 缺少 provider")
            if not str(vs.get("mode", "")).strip():
                errors.append("partA.videoSource 缺少 mode")
            clips = vs.get("clips")
            if clips is not None:
                if not isinstance(clips, list):
                    errors.append("partA.videoSource.clips 须为数组")
                else:
                    for idx, clip in enumerate(clips, 1):
                        if not isinstance(clip, dict):
                            errors.append(f"partA.videoSource.clips[{idx}] 须为对象")
                            continue
                        u = str(clip.get("url", "")).strip()
                        if not u or not u.startswith(("http://", "https://")):
                            errors.append(f"partA.videoSource.clips[{idx}] url 非法 ({u})")
    return errors


def main():
    if len(sys.argv) < 2:
        print("用法：python tools/validate_pack.py <题包.celst.zip> [...]", file=sys.stderr)
        return 2
    failed = False
    for path in sys.argv[1:]:
        errors = validate(path)
        if errors:
            failed = True
            print(f"✗ {path}")
            for e in errors:
                print(f"  - {e}")
        else:
            print(f"✓ {path} 校验通过")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
