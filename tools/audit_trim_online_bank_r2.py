#!/usr/bin/env python3
"""Audit, trim silence waveforms, and normalize ZIP spec across all R2 online bank ZIPs.

Runs on the VPS against `/opt/opencelst/server/data/exercise_catalog.json`:
1. Downloads each R2-stored ZIP (`bank-*`, `daily-*`, `celst-*`).
2. Checks every `.mp3`/`.m4a` file via `ffmpeg silencedetect` and trims excessive
   leading silence (>0.45s -> keep 0.12s) and trailing silence (>0.60s -> keep 0.20s).
3. Upgrades legacy `5000ms` Part B timing in `manifest.json` to canonical
   `partBReplyGapMs=2000`, `partBAnsLeadPauseMs=900`, `partBAnsGapMs=2000`,
   `replyGapMs=2000`, `questionGapMs=2000`, `includesLeadIn=false`.
4. Validates every modified ZIP with `tools/validate_pack.py` before re-uploading
   to R2 under the same key and updating `sizeBytes` in `exercise_catalog.json`
   so `?v=<sizeBytes>` automatically invalidates stale CDN caches.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def _probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def _trim_audio_if_needed(src: Path, dst: Path) -> tuple[bool, float, float]:
    """Trim excessive leading (>0.45s) / trailing (>0.60s) silence from an audio file."""
    dur = _probe_duration(src)
    if dur <= 1.0:
        return False, dur, dur
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "info",
            "-nostats",
            "-i",
            str(src),
            "-af",
            "silencedetect=noise=-42dB:d=0.35",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    silences: list[tuple[float, float]] = []
    cur: float | None = None
    for ln in (proc.stderr or "").splitlines():
        if "silence_start:" in ln:
            try:
                cur = float(ln.split("silence_start:")[1].strip().split()[0])
            except ValueError:
                cur = None
        elif "silence_end:" in ln and cur is not None:
            try:
                end_v = float(ln.split("silence_end:")[1].strip().split()[0])
                silences.append((cur, end_v))
            except ValueError:
                pass
            cur = None
    if cur is not None:
        silences.append((cur, dur))

    new_start = 0.0
    new_end = dur
    if silences and silences[0][0] <= 0.08 and silences[0][1] > 0.45:
        new_start = max(0.0, silences[0][1] - 0.12)
    if silences and silences[-1][1] >= dur - 0.08 and (dur - silences[-1][0]) > 0.60:
        new_end = min(dur, silences[-1][0] + 0.20)

    if new_start <= 0.01 and (dur - new_end) <= 0.01:
        return False, dur, dur
    if new_end - new_start < 0.5:
        return False, dur, dur

    ext = src.suffix.lower()
    if ext == ".m4a":
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-ss", f"{new_start:.3f}",
            "-to", f"{new_end:.3f}",
            "-i", str(src),
            "-c:a", "aac", "-b:a", "96k",
            str(dst),
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-ss", f"{new_start:.3f}",
            "-to", f"{new_end:.3f}",
            "-i", str(src),
            "-c:a", "libmp3lame", "-q:a", "4",
            str(dst),
        ]
    subprocess.run(cmd, check=True)
    new_dur = _probe_duration(dst)
    return True, dur, new_dur


def _normalize_manifest(m: dict[str, Any]) -> bool:
    changed = False
    flow = m.get("flow")
    if isinstance(flow, dict):
        if flow.get("partBReplyGapMs") == 5000:
            flow["partBReplyGapMs"] = 2000
            changed = True
        if flow.get("partBAnsGapMs") == 5000:
            flow["partBAnsGapMs"] = 2000
            changed = True
        if flow.get("partBAnsLeadPauseMs") in (None, 2700) and "partBAnsGapMs" in flow:
            flow["partBAnsLeadPauseMs"] = 900
            changed = True
    pb = m.get("partB")
    if isinstance(pb, dict):
        for q in pb.get("threeQuestions") or []:
            if isinstance(q, dict) and q.get("replyGapMs") == 5000:
                q["replyGapMs"] = 2000
                changed = True
        for a in pb.get("fiveAnswers") or []:
            if isinstance(a, dict):
                if a.get("questionGapMs") == 5000:
                    a["questionGapMs"] = 2000
                    changed = True
                if a.get("includesLeadIn") is not False:
                    a["includesLeadIn"] = False
                    changed = True
    return changed


def process_all(*, apply_changes: bool = False, limit: int = 0) -> int:
    _load_env_file(Path("/etc/opencelst/secrets.env"))
    _load_env_file(REPO_ROOT / "server" / ".env")
    from server import r2_storage
    from tools import validate_pack

    r2 = r2_storage.get_r2_client()
    if not r2.is_configured():
        raise SystemExit("R2 not configured")

    cat_path = REPO_ROOT / "server" / "data" / "exercise_catalog.json"
    cat = json.loads(cat_path.read_text(encoding="utf-8"))
    items = cat.get("items") or []
    r2_items = [it for it in items if isinstance(it, dict) and str(it.get("r2Key") or "").strip()]
    if limit > 0:
        r2_items = r2_items[:limit]

    scanned = 0
    manifest_updated = 0
    audio_trimmed_files = 0
    zips_reuploaded = 0
    catalog_dirty = 0
    errors = 0

    def _flush_catalog() -> None:
        nonlocal catalog_dirty
        if not apply_changes or catalog_dirty <= 0:
            return
        tmp_cat = cat_path.with_suffix(".json.tmp")
        tmp_cat.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_cat, cat_path)
        catalog_dirty = 0

    for it in r2_items:
        pid = str(it.get("id") or "")
        r2_key = str(it.get("r2Key") or "").strip()
        scanned += 1
        data = r2.download_bytes(r2_key)
        if not data:
            print(f"[{scanned}/{len(r2_items)}] {pid} MISSING on R2 ({r2_key})", flush=True)
            errors += 1
            continue

        with tempfile.TemporaryDirectory(prefix=f"r2trim-{pid}-") as td:
            tdir = Path(td)
            in_zip = tdir / "in.zip"
            out_zip = tdir / "out.zip"
            in_zip.write_bytes(data)

            mod_manifest = False
            mod_audio = 0
            with zipfile.ZipFile(in_zip, "r") as zin:
                names = zin.namelist()
                entries: list[tuple[str, bytes]] = []
                for name in names:
                    if name.endswith("/"):
                        continue
                    raw = zin.read(name)
                    if name == "manifest.json":
                        m = json.loads(raw.decode("utf-8"))
                        if _normalize_manifest(m):
                            mod_manifest = True
                            raw = json.dumps(m, ensure_ascii=False, indent=2).encode("utf-8")
                    elif name.lower().endswith((".mp3", ".m4a")):
                        src_a = tdir / f"src_{Path(name).name}"
                        dst_a = tdir / f"dst_{Path(name).name}"
                        src_a.write_bytes(raw)
                        try:
                            trimmed, old_d, new_d = _trim_audio_if_needed(src_a, dst_a)
                        except Exception as exc:
                            print(f"  warn trim {pid}/{name}: {exc}", flush=True)
                            trimmed = False
                        if trimmed and dst_a.is_file():
                            raw = dst_a.read_bytes()
                            mod_audio += 1
                    entries.append((name, raw))

            if not mod_manifest and mod_audio == 0:
                if apply_changes and int(it.get("sizeBytes") or 0) != len(data):
                    it["sizeBytes"] = len(data)
                    catalog_dirty += 1
                    print(f"[sync-size {scanned}/{len(r2_items)}] {pid}: sizeBytes->{len(data)}", flush=True)
                    if catalog_dirty >= 10:
                        _flush_catalog()
                continue

            if mod_manifest:
                manifest_updated += 1
            audio_trimmed_files += mod_audio

            if not apply_changes:
                print(
                    f"[dry-run {scanned}/{len(r2_items)}] {pid}: manifest={mod_manifest} trimmed_audio={mod_audio}",
                    flush=True,
                )
                continue

            with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for name, raw in entries:
                    zout.writestr(name, raw)

            errs = validate_pack.validate(str(out_zip))
            if errs:
                print(f"[ERROR {pid}] validate_pack failed: {errs}", flush=True)
                errors += 1
                continue

            new_bytes = out_zip.read_bytes()
            up_res = r2.upload_bytes(
                r2_key,
                new_bytes,
                content_type="application/zip",
                content_disposition=f'attachment; filename="{Path(r2_key).name}"',
            )
            if not up_res:
                print(f"[ERROR {pid}] R2 upload failed ({r2_key})", flush=True)
                errors += 1
                continue
            it["sizeBytes"] = len(new_bytes)
            zips_reuploaded += 1
            catalog_dirty += 1
            if catalog_dirty >= 10:
                _flush_catalog()
            print(
                f"[updated {scanned}/{len(r2_items)}] {pid}: manifest={mod_manifest} trimmed_audio={mod_audio} size={len(data)}->{len(new_bytes)}",
                flush=True,
            )

    if apply_changes and catalog_dirty > 0:
        _flush_catalog()
        print(f"Updated catalog sizeBytes at {cat_path}", flush=True)

    print(
        f"\nDONE scanned={scanned} manifest_updated={manifest_updated} audio_trimmed_files={audio_trimmed_files} reuploaded={zips_reuploaded} errors={errors}",
        flush=True,
    )
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit & trim all R2 online bank ZIPs")
    ap.add_argument("--apply", action="store_true", help="Re-pack, validate, upload back to R2 & update catalog sizeBytes")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    return process_all(apply_changes=args.apply, limit=args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
