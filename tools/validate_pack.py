#!/usr/bin/env python3
"""校验 .zip 题库包是否符合 OpenCELST 统一试卷包契约。

检查项：
  - zip 可正常解压且根目录包含 manifest.json（根节点必须为 JSON 对象）
  - partB.threeQuestions 长度 == 3、partB.fiveAnswers 长度 == 5
  - manifest.json 引用的每一个音频文件在 zip 中真实存在且 > 1KB
    （包含 videoAsset 时，允许省略 partA.modelAudio）
  - manifest.json 若含 flow / prompts 字段须合法，prompts 引用的音频须存在且 > 1KB
  - partA.text、partC.storyTranscript 不包含括号 ( ) [ ]
  - videoTimeline、subtitles、flow 数值必须为有限非负数（拒绝 NaN / Inf）

全部通过退出码 0，否则打印明确错误并返回非 0。

用法：
  python tools/validate_pack.py papers/sample.zip [更多题包...]
"""
import json
import math
import re
import sys
import zipfile
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))
try:
    from server import rust_accel as _rust_accel
except Exception:
    _rust_accel = None  # type: ignore


def _get_rust():
    if _rust_accel is not None and getattr(_rust_accel, "HAS_RUST_NATIVE", False):
        return _rust_accel.RUST
    return None


def _is_finite_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


VALID_SECTIONS = ("full", "part_a", "part_b", "part_c")


def _normalize_section(manifest):
    raw = str(manifest.get("section") or "full").strip().lower()
    if raw not in VALID_SECTIONS:
        return None
    return raw


def referenced_audio(manifest, section="full"):
    paths = []
    if section in ("full", "part_a"):
        part_a = manifest["partA"]
        model_audio = part_a.get("modelAudio")
        if isinstance(model_audio, str) and model_audio.strip():
            paths.append(model_audio.strip())
        elif not str(part_a.get("videoAsset") or "").strip():
            paths.append(part_a["modelAudio"])
    if section in ("full", "part_b"):
        part_b = manifest["partB"]
        paths.append(part_b["dialogueAudio"])
        paths += [q["computerReplyAudio"] for q in part_b["threeQuestions"]]
        paths += [q["questionAudio"] for q in part_b["fiveAnswers"]]
    if section in ("full", "part_c"):
        part_c = manifest["partC"]
        paths.append(part_c["storyAudio"])
    prompts = manifest.get("prompts")
    if isinstance(prompts, dict):
        for v in prompts.values():
            if isinstance(v, str) and v.strip():
                paths.append(v.strip())
    return paths


def validate(path):
    rs = _get_rust()
    if rs is not None:
        return list(rs.validate_zip_pack(str(path)))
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

    if not isinstance(manifest, dict):
        return ["manifest.json 根节点必须为 JSON 对象"]

    if not str(manifest.get("id") or "").strip():
        errors.append("manifest.json 缺少 id")
    if not str(manifest.get("title") or "").strip():
        errors.append("manifest.json 缺少 title")

    flow = manifest.get("flow")
    if flow is not None:
        if not isinstance(flow, dict):
            errors.append("manifest.json 的 flow 须为对象")
        else:
            for k, v in flow.items():
                if not _is_finite_num(v) or v < 0:
                    errors.append(f"manifest.json 的 flow.{k} 非法 ({v!r})")

    prompts = manifest.get("prompts")
    if prompts is not None:
        if not isinstance(prompts, dict):
            errors.append("manifest.json 的 prompts 须为对象")
        else:
            for k, v in prompts.items():
                if not isinstance(v, str) or not v.strip():
                    errors.append(f"manifest.json 的 prompts.{k} 须为非空路径字符串")

    section = _normalize_section(manifest)
    if section is None:
        errors.append(f"manifest.json 的 section 不受支持（仅支持 full/part_a/part_b/part_c）：{manifest.get('section')!r}")
        section = "full"

    part_a = manifest.get("partA")
    part_b = manifest.get("partB")
    part_c = manifest.get("partC")
    if not isinstance(part_a, dict):
        part_a = {}
        if section in ("full", "part_a"):
            errors.append("manifest.json 缺少 partA 对象")
    if not isinstance(part_b, dict):
        part_b = {}
        if section in ("full", "part_b"):
            errors.append("manifest.json 缺少 partB 对象")
    if not isinstance(part_c, dict):
        part_c = {}
        if section in ("full", "part_c"):
            errors.append("manifest.json 缺少 partC 对象")

    if section in ("full", "part_a"):
        part_a_text = part_a.get("text")
        if not isinstance(part_a_text, str) or not part_a_text.strip():
            errors.append("partA.text 不能为空")
        elif re.search(r"[()\[\]]", part_a_text):
            errors.append("partA.text 包含括号 ( ) [ ]")

    if section in ("full", "part_b"):
        if not isinstance(part_b.get("scenarioZh"), str) or not part_b.get("scenarioZh", "").strip():
            errors.append("partB.scenarioZh 不能为空")

        dialogue_pc = part_b.get("dialoguePlayCount")
        if dialogue_pc is not None and (not isinstance(dialogue_pc, int) or isinstance(dialogue_pc, bool) or dialogue_pc not in (1, 2)):
            errors.append(f"partB.dialoguePlayCount 须为 1 或 2（实际 {dialogue_pc!r}）")

        three_qs = part_b.get("threeQuestions", [])
        if not isinstance(three_qs, list) or len(three_qs) != 3:
            errors.append(f"threeQuestions 应为 3 题，实际 {len(three_qs) if isinstance(three_qs, list) else 0} 题")
        else:
            for idx, q in enumerate(three_qs, 1):
                if not isinstance(q, dict):
                    errors.append(f"threeQuestions[{idx}] 须为对象")
                    continue
                if not str(q.get("promptZh") or "").strip():
                    errors.append(f"threeQuestions[{idx}] 缺少 promptZh")
                if not str(q.get("computerReplyTranscript") or "").strip():
                    errors.append(f"threeQuestions[{idx}] 缺少 computerReplyTranscript")
                rpc = q.get("replyPlayCount")
                if rpc is not None and (not isinstance(rpc, int) or isinstance(rpc, bool) or rpc not in (1, 2)):
                    errors.append(f"threeQuestions[{idx}].replyPlayCount 须为 1 或 2")
                rgm = q.get("replyGapMs")
                if rgm is not None and (not _is_finite_num(rgm) or rgm < 0):
                    errors.append(f"threeQuestions[{idx}].replyGapMs 非法 ({rgm!r})")

        five_ans = part_b.get("fiveAnswers", [])
        if not isinstance(five_ans, list) or len(five_ans) != 5:
            errors.append(f"fiveAnswers 应为 5 题，实际 {len(five_ans) if isinstance(five_ans, list) else 0} 题")
        else:
            for idx, q in enumerate(five_ans, 1):
                if not isinstance(q, dict):
                    errors.append(f"fiveAnswers[{idx}] 须为对象")
                    continue
                if not str(q.get("questionEn") or "").strip():
                    errors.append(f"fiveAnswers[{idx}] 缺少 questionEn")
                qpc = q.get("questionPlayCount")
                if qpc is not None and (not isinstance(qpc, int) or isinstance(qpc, bool) or qpc not in (1, 2)):
                    errors.append(f"fiveAnswers[{idx}].questionPlayCount 须为 1 或 2")
                qgm = q.get("questionGapMs")
                if qgm is not None and (not _is_finite_num(qgm) or qgm < 0):
                    errors.append(f"fiveAnswers[{idx}].questionGapMs 非法 ({qgm!r})")
                ili = q.get("includesLeadIn")
                if ili is not None and not isinstance(ili, bool):
                    errors.append(f"fiveAnswers[{idx}].includesLeadIn 须为布尔值")

    if section in ("full", "part_c"):
        if not isinstance(part_c.get("storyHintZh"), str) or not part_c.get("storyHintZh", "").strip():
            errors.append("partC.storyHintZh 不能为空")
        if not isinstance(part_c.get("keywords"), list) or not part_c.get("keywords"):
            errors.append("partC.keywords 不能为空")
        story_transcript = part_c.get("storyTranscript")
        if not isinstance(story_transcript, str) or not story_transcript.strip():
            errors.append("partC.storyTranscript 不能为空")
        elif re.search(r"[()\[\]]", story_transcript):
            errors.append("partC.storyTranscript 包含括号 ( ) [ ]")
        if not isinstance(part_c.get("keyPoints"), list) or not part_c.get("keyPoints"):
            errors.append("partC.keyPoints 不能为空")

    try:
        for audio in referenced_audio(manifest, section=section):
            if not isinstance(audio, str) or not audio.strip():
                errors.append(f"音频路径非法：{audio!r}")
                continue
            if audio not in names:
                errors.append(f"缺少音频文件 {audio}")
            elif names[audio] <= 1024:
                errors.append(f"音频文件 {audio} 过小（{names[audio]} 字节，须 > 1KB）")
    except (KeyError, TypeError) as e:
        errors.append(f"manifest.json 缺少字段 {e}")

    if section in ("full", "part_a"):
        video_asset = part_a.get("videoAsset")
        if video_asset:
            if video_asset not in names:
                errors.append(f"缺少视频文件 {video_asset}")
            elif names[video_asset] <= 10240:
                errors.append(f"视频文件 {video_asset} 过小（{names[video_asset]} 字节，须 > 10KB）")
        elif not str(part_a.get("modelAudio") or "").strip():
            errors.append("partA.modelAudio 与 partA.videoAsset 不能同时为空")

    subtitles = part_a.get("subtitles") if section in ("full", "part_a") else None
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
                txt = str(cue.get("text") or "").strip()
                if not _is_finite_num(s_ms) or not _is_finite_num(e_ms) or s_ms < 0 or e_ms < s_ms:
                    errors.append(f"partA.subtitles[{idx}] 时间轴非法 ({s_ms}..{e_ms})")
                if not txt:
                    errors.append(f"partA.subtitles[{idx}] text 为空")

    vt = part_a.get("videoTimeline") if section in ("full", "part_a") else None
    if vt is not None:
        if not isinstance(vt, dict):
            errors.append("partA.videoTimeline 须为对象")
        else:
            for k in ("listenStartSec", "listenEndSec", "recStartSec", "recEndSec"):
                v = vt.get(k)
                if not _is_finite_num(v) or v < 0:
                    errors.append(f"partA.videoTimeline.{k} 非法 ({v})")
            if (
                _is_finite_num(vt.get("listenStartSec"))
                and _is_finite_num(vt.get("listenEndSec"))
                and vt["listenEndSec"] <= vt["listenStartSec"]
            ):
                errors.append("partA.videoTimeline.listenEndSec 须大于 listenStartSec")
            if (
                _is_finite_num(vt.get("recStartSec"))
                and _is_finite_num(vt.get("recEndSec"))
                and vt["recEndSec"] <= vt["recStartSec"]
            ):
                errors.append("partA.videoTimeline.recEndSec 须大于 recStartSec")

    vs = part_a.get("videoSource") if section in ("full", "part_a") else None
    if vs is not None:
        if not isinstance(vs, dict):
            errors.append("partA.videoSource 须为对象")
        else:
            if not str(vs.get("provider") or "").strip():
                errors.append("partA.videoSource 缺少 provider")
            if not str(vs.get("mode") or "").strip():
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
                        u = str(clip.get("url") or "").strip()
                        if not u or not u.startswith(("http://", "https://")):
                            errors.append(f"partA.videoSource.clips[{idx}] url 非法 ({u})")
    return errors


def main():
    if len(sys.argv) < 2:
        print("用法：python tools/validate_pack.py <题包.zip> [...]", file=sys.stderr)
        return 2
    failed = False
    rs = _get_rust()
    if rs is not None and len(sys.argv[1:]) > 1:
        results = rs.validate_zip_packs_parallel(sys.argv[1:])
        for path, errors in results:
            if errors:
                failed = True
                print(f"✗ {path}")
                for e in errors:
                    print(f"  - {e}")
            else:
                print(f"✓ {path} 校验通过")
        return 1 if failed else 0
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
