#!/usr/bin/env python3
"""Rebuild Part A videos for existing AI papers as R2 self-hosted muted 720p MP4s.

Downloads each paper's full and `-part_a` ZIP from R2, measures exact `media/partA/audio.mp3`
duration, fetches downloadable HD landscape clips matching the paper topic, trims/concats
and transcodes them into a muted 1280x720 H.264 `+faststart` MP4, verifies via ffprobe,
uploads to `videos/part_a/<paper_id>.mp4`, rewrites manifests inside both ZIPs (removing
all external clip/poster URLs), updates `exercise_catalog.json`, and verifies live HTTPS
playback (200 HEAD, video/mp4, Accept-Ranges, 206 head & mid-file Range, live ffprobe).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

from server import exercise_catalog, part_a_video, r2_storage  # noqa: E402
import validate_pack  # noqa: E402

DEFAULT_DAILY_20270101_PAPERS: list[tuple[str, str]] = [
    ("daily-20270101-01", "community garden workshop tools"),
    ("daily-20270101-02", "wetland birds wildlife nature"),
    ("daily-20270101-03", "mountain road bus library village"),
    ("daily-20270101-04", "city night sky stars lights"),
    ("daily-20270101-05", "deep ocean underwater coral marine"),
]


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def _probe_audio_duration_from_zip(zip_path: Path, tmp_dir: Path) -> float:
    with zipfile.ZipFile(zip_path, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        pa = manifest.get("partA") or {}
        audio_key = str(pa.get("modelAudio") or "media/partA/audio.mp3").strip()
        if audio_key not in zf.namelist():
            return float(pa.get("recordSec") or 60.0)
        mp3_path = tmp_dir / "partA_probe.mp3"
        mp3_path.write_bytes(zf.read(audio_key))
        dur = part_a_video.probe_duration(mp3_path)
        if dur >= 10.0:
            return dur
        return float(pa.get("recordSec") or 60.0)


def _rewrite_zip_manifest_hosted_video(
    src_zip: Path,
    dst_zip: Path,
    *,
    video_source: dict[str, Any],
    hosted_url: str,
    duration_sec: float,
) -> dict[str, Any]:
    with zipfile.ZipFile(src_zip, "r") as zin:
        manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
        pa = manifest.setdefault("partA", {})
        pa.pop("videoAsset", None)
        pa["videoUrl"] = hosted_url
        pa["videoSource"] = video_source
        pa["recordSec"] = int(round(duration_sec))
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

        with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename in ("manifest.json", "video/partA.mp4", "media/partA/video.mp4"):
                    continue
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("manifest.json", manifest_bytes)
    errs = validate_pack.validate(str(dst_zip))
    if errs:
        raise RuntimeError(f"validate_pack failed for {dst_zip.name}: {errs}")
    return manifest


def _verify_live_hosted_url(url: str) -> dict[str, Any]:
    # 1. HEAD
    req_head = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "OpenCELST-Verify/1.0"})
    with urllib.request.urlopen(req_head, timeout=20) as resp:
        assert resp.status == 200, f"HEAD {url} status={resp.status}"
        ctype = resp.headers.get("Content-Type", "")
        ar = resp.headers.get("Accept-Ranges", "")
        clen = int(resp.headers.get("Content-Length", "0") or 0)
        assert "video/mp4" in ctype.lower(), f"Bad Content-Type: {ctype}"
        assert "bytes" in ar.lower(), f"Missing Accept-Ranges: {ar}"
        assert clen > 32 * 1024, f"File too small: {clen}"

    # 2. Range start
    req_r1 = urllib.request.Request(
        url, headers={"User-Agent": "OpenCELST-Verify/1.0", "Range": "bytes=0-65535"}
    )
    with urllib.request.urlopen(req_r1, timeout=20) as resp:
        assert resp.status == 206, f"Range start status={resp.status}"
        b1 = resp.read()
        assert len(b1) == 65536, f"Range start len={len(b1)}"

    # 3. Range mid-file (seek test)
    mid = min(max(65536, clen // 2), max(65536, clen - 65536))
    mid_end = min(clen - 1, mid + 65535)
    req_r2 = urllib.request.Request(
        url, headers={"User-Agent": "OpenCELST-Verify/1.0", "Range": f"bytes={mid}-{mid_end}"}
    )
    with urllib.request.urlopen(req_r2, timeout=20) as resp:
        assert resp.status == 206, f"Range mid status={resp.status}"
        b2 = resp.read()
        assert len(b2) == (mid_end - mid + 1), f"Range mid len={len(b2)}"

    # 4. Live ffprobe
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", url],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    vstreams = [s for s in streams if s.get("codec_type") == "video"]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]
    assert len(vstreams) >= 1, "No video stream"
    assert len(astreams) == 0, f"Expected muted MP4 (0 audio streams), got {len(astreams)}"
    assert vstreams[0].get("codec_name") == "h264", f"Bad vcodec: {vstreams[0].get('codec_name')}"
    assert int(vstreams[0].get("width") or 0) == 1280
    assert int(vstreams[0].get("height") or 0) == 720
    dur = float((info.get("format") or {}).get("duration") or vstreams[0].get("duration") or 0.0)
    return {"contentLength": clen, "duration": round(dur, 2), "contentType": ctype, "acceptRanges": ar}


def _update_catalog_entries(
    catalog_path: Path,
    updates: dict[str, dict[str, Any]],
) -> None:
    if not catalog_path.is_file() or not updates:
        return
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else []
    changed = 0
    for item in items:
        pid = str(item.get("id") or "")
        if pid in updates:
            item.update(updates[pid])
            changed += 1
    if changed:
        tmp = catalog_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, catalog_path)
    print(f"[catalog] updated {changed} entries in {catalog_path}")


async def _rehost_one(
    paper_id: str,
    query: str,
    date_str: str,
    r2: r2_storage.R2StorageClient,
    catalog_updates: dict[str, dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    full_key = f"exercises/{date_str}/{paper_id}.zip"
    part_a_key = f"exercises/{date_str}/{paper_id}-part_a.zip"
    print(f"\n=== [{paper_id}] query={query!r} ===")
    full_bytes = r2.download_bytes(full_key, timeout=60.0)
    if not full_bytes:
        raise RuntimeError(f"Failed to download {full_key} from R2")
    part_a_bytes = r2.download_bytes(part_a_key, timeout=60.0)

    with tempfile.TemporaryDirectory(prefix=f"rehost-{paper_id}-") as td:
        td_path = Path(td)
        full_zip = td_path / f"{paper_id}.zip"
        full_zip.write_bytes(full_bytes)
        audio_dur = _probe_audio_duration_from_zip(full_zip, td_path)
        print(f"  partA audio duration: {audio_dur:.2f}s")

        # Search downloadable HD clips matching the paper topic (skip slow/broken archival servers).
        cand_clips = await part_a_video.search_topic_part_a_clips(
            query,
            target_duration_sec=audio_dur,
        )
        print(f"  found {len(cand_clips)} candidate clip(s)")
        # Prioritize reliable fast CDNs (coverr/vimeo/pexels/pixabay) over slow museum mirrors.
        def _src_rank(c: dict[str, Any]) -> int:
            s = str(c.get("source") or "").lower()
            return {"coverr": 0, "vimeo": 1, "pexels": 2, "pixabay": 3, "wikimedia": 4, "europeana": 5}.get(s, 6)

        cand_clips.sort(key=_src_rank)
        if dry_run:
            return {"paper_id": paper_id, "audio_dur": audio_dur, "candidates": len(cand_clips), "dry_run": True}

        hosted = await part_a_video.host_part_a_video_on_r2(
            paper_id=paper_id,
            clips=cand_clips,
            target_duration_sec=audio_dur,
            r2_client=r2,
            allow_refetch=True,
            query_hint=query,
        )
        hosted_url = hosted["hosted_url"]
        video_source = hosted["video_source"]
        print(
            f"  hosted: {hosted_url} ({hosted['size_bytes'] / 1024 / 1024:.2f} MB, "
            f"{hosted['duration_sec']}s, providers={hosted['source_providers']})"
        )

        # Rewrite & re-upload full ZIP
        new_full_zip = td_path / f"{paper_id}.new.zip"
        _rewrite_zip_manifest_hosted_video(
            full_zip,
            new_full_zip,
            video_source=video_source,
            hosted_url=hosted_url,
            duration_sec=audio_dur,
        )
        up_full = r2.upload_file(full_key, new_full_zip, content_type="application/zip", timeout=120.0)
        if not up_full.get("ok"):
            raise RuntimeError(f"Failed to re-upload {full_key}: {up_full}")
        catalog_updates[paper_id] = {
            "videoUrl": hosted_url,
            "posterUrl": "",
            "sizeBytes": new_full_zip.stat().st_size,
            "sourceLabel": "AI 模拟卷",
        }

        # Rewrite & re-upload -part_a ZIP if present
        if part_a_bytes:
            pa_zip = td_path / f"{paper_id}-part_a.zip"
            pa_zip.write_bytes(part_a_bytes)
            new_pa_zip = td_path / f"{paper_id}-part_a.new.zip"
            _rewrite_zip_manifest_hosted_video(
                pa_zip,
                new_pa_zip,
                video_source=video_source,
                hosted_url=hosted_url,
                duration_sec=audio_dur,
            )
            up_pa = r2.upload_file(part_a_key, new_pa_zip, content_type="application/zip", timeout=120.0)
            if not up_pa.get("ok"):
                raise RuntimeError(f"Failed to re-upload {part_a_key}: {up_pa}")
            catalog_updates[f"{paper_id}-part_a"] = {
                "videoUrl": hosted_url,
                "posterUrl": "",
                "sizeBytes": new_pa_zip.stat().st_size,
                "sourceLabel": "AI 模拟卷",
            }

        verify = _verify_live_hosted_url(hosted_url)
        print(f"  live verify OK: {verify}")
        return {"paper_id": paper_id, "hosted_url": hosted_url, "verify": verify, "providers": hosted["source_providers"]}


async def _amain() -> int:
    parser = argparse.ArgumentParser(description="Rehost Part A videos for AI papers on R2")
    parser.add_argument("--date", default="2027-01-01")
    parser.add_argument("--catalog", default=str(REPO_ROOT / "server" / "data" / "exercise_catalog.json"))
    parser.add_argument("--env-file", default="/etc/opencelst/secrets.env")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default="", help="Comma-separated paper IDs to process")
    args = parser.parse_args()

    _load_env_file(Path(args.env_file))
    r2 = r2_storage.get_r2_client()
    if not r2.has_public_mirror():
        print("ERROR: R2 public mirror is not configured", file=sys.stderr)
        return 2

    only_set = {x.strip() for x in args.only.split(",") if x.strip()}
    targets = [p for p in DEFAULT_DAILY_20270101_PAPERS if not only_set or p[0] in only_set]
    if not targets:
        print("No matching target papers", file=sys.stderr)
        return 1

    catalog_updates: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for pid, query in targets:
        res = await _rehost_one(pid, query, args.date, r2, catalog_updates, dry_run=args.dry_run)
        results.append(res)

    if not args.dry_run:
        _update_catalog_entries(Path(args.catalog), catalog_updates)

    print("\n=== SUMMARY ===")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_amain()))
