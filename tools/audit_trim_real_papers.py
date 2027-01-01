#!/usr/bin/env python3
"""Audit all 48 real exam papers for duplicate baked-in prompt markers and timing anomalies.

Runs offline against `assets/papers/*.json` and `papers/real/*.json`.
Reports any suspicious text lead-ins (e.g. "Now listen to the speaker",
"Please get ready to answer") or abnormal segment durations so duplicated
prompt audio can be reviewed and trimmed cleanly without cutting exam content.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_DIR = REPO_ROOT / "papers" / "real"
ASSETS_DIR = REPO_ROOT / "assets" / "papers"

_PROMPT_MARKERS = re.compile(
    r"(now\s+please\s+listen\s+to\s+the\s+speaker|"
    r"please\s+get\s+ready\s+to\s+answer\s+the\s+(?:first|second|third|fourth|fifth|\d+)|"
    r"in\s+this\s+part,?\s+you\s+are\s+required\s+to|"
    r"you\s+have\s+(?:twenty|thirty|sixty|ten)\s+seconds\s+to)",
    re.IGNORECASE,
)


def audit_paper(path: Path) -> list[str]:
    issues: list[str] = []
    data = json.loads(path.read_text(encoding="utf-8"))
    pid = data.get("id", path.stem)

    flow = data.get("flow") or {}
    if flow.get("partBReplyGapMs") != 2000:
        issues.append(f"{pid}: flow.partBReplyGapMs={flow.get('partBReplyGapMs')} (expected 2000)")
    if flow.get("partBAnsLeadPauseMs") != 900:
        issues.append(f"{pid}: flow.partBAnsLeadPauseMs={flow.get('partBAnsLeadPauseMs')} (expected 900)")
    if flow.get("partBAnsGapMs") != 2000:
        issues.append(f"{pid}: flow.partBAnsGapMs={flow.get('partBAnsGapMs')} (expected 2000)")

    pa = data.get("partA") or {}
    pa_text = str(pa.get("text") or "")
    if _PROMPT_MARKERS.search(pa_text):
        issues.append(f"{pid}: partA.text contains baked-in prompt marker")
    listen_dur = float(pa.get("listenEndSec") or 0) - float(pa.get("listenStartSec") or 0)
    if listen_dur > 75.0:
        issues.append(f"{pid}: partA listen segment looks long ({listen_dur:.1f}s > 75s)")

    pb = data.get("partB") or {}
    dt = str(pb.get("dialogueTranscript") or "")
    if _PROMPT_MARKERS.search(dt):
        issues.append(f"{pid}: partB.dialogueTranscript contains prompt marker")
    for idx, q in enumerate(pb.get("threeQuestions") or [], 1):
        tr = str(q.get("computerReplyTranscript") or "")
        if _PROMPT_MARKERS.search(tr):
            issues.append(f"{pid}: 3Q[{idx}] reply transcript contains prompt marker")
    for idx, a in enumerate(pb.get("fiveAnswers") or [], 1):
        qe = str(a.get("questionEn") or "")
        if _PROMPT_MARKERS.search(qe):
            issues.append(f"{pid}: 5A[{idx}] questionEn contains lead-in prompt marker")
        if a.get("includesLeadIn") is not False:
            issues.append(f"{pid}: 5A[{idx}] includesLeadIn={a.get('includesLeadIn')}")

    pc = data.get("partC") or {}
    st = str(pc.get("storyTranscript") or "")
    if _PROMPT_MARKERS.search(st):
        issues.append(f"{pid}: partC.storyTranscript contains prompt marker")

    return issues


def main() -> int:
    files = sorted(REAL_DIR.glob("*.json"))
    all_issues: list[str] = []
    drift_count = 0
    for f in files:
        asset_f = ASSETS_DIR / f.name
        if not asset_f.is_file() or asset_f.read_bytes() != f.read_bytes():
            all_issues.append(f"{f.stem}: drift between papers/real and assets/papers")
            drift_count += 1
        all_issues.extend(audit_paper(f))

    print(f"Audited {len(files)} real papers: {len(all_issues)} issue(s), {drift_count} drift(s).")
    for line in all_issues:
        print(" -", line)
    return 1 if all_issues else 0


if __name__ == "__main__":
    sys.exit(main())
