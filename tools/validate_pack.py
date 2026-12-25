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

    part_b = manifest.get("partB", {})
    if len(part_b.get("threeQuestions", [])) != 3:
        errors.append(f"threeQuestions 应为 3 题，实际 {len(part_b.get('threeQuestions', []))} 题")
    if len(part_b.get("fiveAnswers", [])) != 5:
        errors.append(f"fiveAnswers 应为 5 题，实际 {len(part_b.get('fiveAnswers', []))} 题")

    try:
        for audio in referenced_audio(manifest):
            if audio not in names:
                errors.append(f"缺少音频文件 {audio}")
            elif names[audio] <= 1024:
                errors.append(f"音频文件 {audio} 过小（{names[audio]} 字节，须 > 1KB）")
    except KeyError as e:
        errors.append(f"manifest.json 缺少字段 {e}")

    if re.search(r"[()\[\]]", manifest.get("partA", {}).get("text", "")):
        errors.append("partA.text 包含括号 ( ) [ ]")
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
