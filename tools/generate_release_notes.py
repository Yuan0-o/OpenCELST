#!/usr/bin/env python3
"""Generate concise Chinese release notes (~300 chars) for stable GitHub Releases."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


def _collect_commits(repo_root: Path, current_tag: str) -> list[str]:
    prev_tag = ""
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "tag", "--list", "v*.*.*", "--sort=-v:refname"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            t = line.strip()
            if t and t != current_tag and re.fullmatch(r"v\d+\.\d+\.\d+", t):
                prev_tag = t
                break
    except Exception:
        prev_tag = ""

    cmd = ["git", "-C", str(repo_root), "log", "--no-merges", "--pretty=format:%s", "-n", "40"]
    if prev_tag:
        cmd.append(f"{prev_tag}..HEAD")
    try:
        raw = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL)
        return [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("chore(release):")]
    except Exception:
        return []


def _classify_commits(subjects: list[str]) -> tuple[list[str], list[str], list[str]]:
    feats: list[str] = []
    fixes: list[str] = []
    others: list[str] = []
    for s in subjects:
        clean = re.sub(r"^(?:feat|fix|perf|refactor|ui|ci|chore|docs)(?:\([^)]*\))?:\s*", "", s, flags=re.I).strip()
        if not clean:
            continue
        lower = s.lower()
        if lower.startswith("feat"):
            if clean not in feats:
                feats.append(clean)
        elif lower.startswith(("fix", "perf")):
            if clean not in fixes:
                fixes.append(clean)
        else:
            if clean not in others:
                others.append(clean)
    return feats, fixes, others


def build_release_notes(
    *,
    version: str,
    build_number: str = "",
    build_id: str = "",
    repo_root: Path | None = None,
) -> str:
    ver = version.strip().lstrip("v")
    tag = f"v{ver}"
    subjects = _collect_commits(repo_root or Path.cwd(), tag)
    feats, fixes, others = _classify_commits(subjects)

    lines = [
        f"OpenCELST {tag} 正式稳定版现已发布，支持全平台同包名与同签名无缝覆盖升级，官网下载页与客户端更新通道已同步切换至最新稳定版本。",
        "",
    ]
    if feats or fixes or others:
        picked: list[str] = []
        if feats:
            picked.append("功能改进：" + "；".join(feats[:4]) + "。")
        if fixes:
            picked.append("问题修复与优化：" + "；".join(fixes[:4]) + "。")
        if not feats and not fixes and others:
            picked.append("主要更新：" + "；".join(others[:4]) + "。")
        lines.append("".join(picked))
        lines.append("")
    else:
        lines.append("本版本重点提升全平台运行稳定性、考试与评分链路可靠性以及界面交互一致性，建议所有正式版用户及时升级。")
        lines.append("")

    lines.append(
        "安装包说明：包含已正式签名 Android APK（cv.opencelst.app）、未签名 iOS IPA（需自签安装）、"
        "Windows x64 安装包与便携版 EXE、MacOS Universal DMG（Apple Silicon & Intel 通用包，"
        "未公证首次启动请右键打开或在隐私与安全性中仍要打开）及单文件 Linux AppImage。"
    )
    meta: list[str] = [f"<!-- opencelst-app-version:{ver} -->"]
    if build_number:
        meta.append(f"<!-- opencelst-build-number:{build_number} -->")
    if build_id:
        meta.append(f"<!-- opencelst-build-id:{build_id} -->")
    return "\n".join(lines) + "\n\n" + "\n".join(meta) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate stable release notes")
    ap.add_argument("--version", required=True)
    ap.add_argument("--build-number", default="")
    ap.add_argument("--build-id", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    notes = build_release_notes(
        version=args.version,
        build_number=args.build_number,
        build_id=args.build_id,
    )
    if args.out:
        Path(args.out).write_text(notes, encoding="utf-8")
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
