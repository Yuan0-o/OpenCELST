#!/usr/bin/env python3
"""Resolve a strictly monotonic internal build number for OpenCELST releases.

The user-facing semantic version stays at `1.0.0`, while every CI build gets a
strictly increasing integer build number across Android `versionCode`, Apple
`CFBundleVersion`, Windows PE `FilePrivatePart`, Linux AppImage metadata, and
Web `version.json`.

Usage:
  python3 tools/resolve_build_number.py \
    --run-number "${{ github.run_number }}" \
    --repo "${{ github.repository }}" \
    --github-output "$GITHUB_OUTPUT"
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

MIN_BUILD_NUMBER = 2
MAX_BUILD_NUMBER = 65000  # Fits Windows 16-bit PE FilePrivatePart (0..65535)

MARKER_RE = re.compile(r"<!--\s*opencelst-build-number:(\d+)\s*-->")
FALLBACK_RE = re.compile(r"\bBuild\s*#(\d+)\b", re.IGNORECASE)
NATIVE_ASSET_EXT_RE = re.compile(
    r"\.(?:apk|ipa|exe|msi|msix|dmg|pkg|AppImage|deb|rpm|tar\.gz)$",
    re.IGNORECASE,
)
PREVIEW_TAG_RE = re.compile(
    r"(?:^|[-_.])(?:alpha|beta|rc|pre|preview|dev|canary|nightly)(?:[-_.\d]|$)",
    re.IGNORECASE,
)
PREVIEW_NAME_RE = re.compile(
    r"(?:\bv?\d+\.\d+\.\d+-(?:alpha|beta|rc|pre|preview|dev)\b|预览版|\bpreview\b)",
    re.IGNORECASE,
)


def extract_prev_build_from_notes(notes: str) -> int:
    """Extract the highest recorded build number from GitHub release notes."""
    if not notes:
        return 1
    matches = [int(m) for m in MARKER_RE.findall(notes)]
    if matches:
        return max(matches)
    fallback = [int(m) for m in FALLBACK_RE.findall(notes)]
    if fallback:
        return max(fallback)
    return 1


def query_release_notes(repo: str, tag: str = "latest") -> str:
    """Read release body for the given tag via `gh` CLI."""
    try:
        proc = subprocess.run(
            [
                "gh",
                "release",
                "view",
                tag,
                "--repo",
                repo,
                "--json",
                "body",
                "-q",
                ".body",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        print(f"[build-number] Notice: unable to query {tag} release ({exc}); defaulting prev_build=1", file=sys.stderr)
        return ""
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        print(
            f"[build-number] Notice: {tag} release query returned {proc.returncode} ({err}); defaulting prev_build=1",
            file=sys.stderr,
        )
        return ""
    return proc.stdout or ""


def query_latest_release_notes(repo: str) -> str:
    """Read release body for the rolling `latest` tag via `gh` CLI."""
    return query_release_notes(repo, "latest")


def query_max_prev_build(repo: str, tags: list[str]) -> int:
    """Return the highest build number recorded across the given release tags."""
    if not tags:
        return 1
    return max(extract_prev_build_from_notes(query_release_notes(repo, tag)) for tag in tags)


def _has_native_asset(release: dict) -> bool:
    assets = release.get("assets")
    if not isinstance(assets, list):
        return False
    return any(
        isinstance(asset, dict) and NATIVE_ASSET_EXT_RE.search(str(asset.get("name") or ""))
        for asset in assets
    )


def _is_stable_rel(release: dict) -> bool:
    if not isinstance(release, dict):
        return False
    if release.get("draft") or release.get("prerelease"):
        return False
    tag = str(release.get("tag_name") or "").strip()
    name = str(release.get("name") or "").strip()
    if tag and PREVIEW_TAG_RE.search(tag):
        return False
    if name and PREVIEW_NAME_RE.search(name):
        return False
    return True


def query_recent_releases(repo: str, limit: int = 30) -> list[dict]:
    """Fetch recent GitHub Releases via `gh api` (returns [] on failure)."""
    try:
        proc = subprocess.run(
            ["gh", "api", f"repos/{repo}/releases?per_page={limit}"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        print(
            f"[build-number] Notice: unable to list recent releases for {repo} ({exc}); falling back to tag queries",
            file=sys.stderr,
        )
        return []
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        print(
            f"[build-number] Notice: listing recent releases returned {proc.returncode} ({err}); falling back to tag queries",
            file=sys.stderr,
        )
        return []
    try:
        data = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError as exc:
        print(
            f"[build-number] Notice: invalid JSON from recent releases API ({exc}); falling back to tag queries",
            file=sys.stderr,
        )
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def extract_max_build_from_releases(releases: list[dict]) -> int:
    """Return the highest build number found across all non-draft releases."""
    best = 1
    for rel in releases or []:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        best = max(best, extract_prev_build_from_notes(str(rel.get("body") or "")))
    return best


def resolve_prev_release_tag(releases: list[dict], *, channel: str, target_tag: str) -> str:
    """Choose the best existing release tag to download previous binaries from."""
    valid = [rel for rel in (releases or []) if isinstance(rel, dict) and not rel.get("draft")]
    ch = (channel or "").strip().lower()
    if ch == "preview":
        for rel in valid:
            if str(rel.get("tag_name") or "").strip() == "preview" and _has_native_asset(rel):
                return "preview"
        for rel in valid:
            if _is_stable_rel(rel) and _has_native_asset(rel):
                return str(rel.get("tag_name") or "").strip()
        return ""

    target = (target_tag or "").strip()
    if target:
        for rel in valid:
            if str(rel.get("tag_name") or "").strip() == target and _has_native_asset(rel):
                return target
    for rel in valid:
        if _is_stable_rel(rel) and _has_native_asset(rel):
            return str(rel.get("tag_name") or "").strip()
    return ""


def resolve_build_number(run_number: int, prev_build: int) -> int:
    """Return max(run_number, prev_build + 1, 2) validated for all platforms."""
    if run_number < 0:
        raise ValueError(f"run_number must be non-negative, got {run_number}")
    if prev_build < 0:
        raise ValueError(f"prev_build must be non-negative, got {prev_build}")
    build_number = max(run_number, prev_build + 1, MIN_BUILD_NUMBER)
    if build_number > MAX_BUILD_NUMBER:
        raise ValueError(
            f"Resolved build_number {build_number} exceeds cross-platform safe ceiling {MAX_BUILD_NUMBER}"
        )
    return build_number


def write_github_output(
    path: Path,
    build_number: int,
    prev_build: int,
    prev_release_tag: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"build_number={build_number}\n")
        fh.write(f"prev_build_number={prev_build}\n")
        if prev_release_tag is not None:
            fh.write(f"prev_release_tag={prev_release_tag}\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Resolve monotonic OpenCELST build number")
    ap.add_argument("--run-number", type=int, required=True, help="CI run number (e.g. github.run_number)")
    ap.add_argument("--prev-build", type=int, default=None, help="Override previous published build number")
    ap.add_argument("--prev-notes", default=None, help="Parse previous build number directly from notes text")
    ap.add_argument("--repo", default=None, help="GitHub owner/repo to query release notes")
    ap.add_argument(
        "--release-tag",
        dest="release_tags",
        action="append",
        default=None,
        help="Release tag to inspect for previous build number (repeatable; defaults to latest and preview)",
    )
    ap.add_argument(
        "--scan-recent",
        action="store_true",
        default=False,
        help="Scan recent GitHub Releases to find max build number across versioned tags and pick prev_release_tag",
    )
    ap.add_argument("--channel", default="", help="Target release channel (preview or stable)")
    ap.add_argument("--target-tag", default="", help="Target release tag (e.g. preview or v1.0.0)")
    ap.add_argument("--github-output", default=None, help="Optional path to append GITHUB_OUTPUT key=value pairs")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    prev_release_tag: str | None = None
    if args.prev_build is not None:
        prev_build = args.prev_build
    elif args.prev_notes is not None:
        prev_build = extract_prev_build_from_notes(args.prev_notes)
    elif args.repo:
        tags = args.release_tags or ["latest", "preview"]
        if args.scan_recent:
            recent = query_recent_releases(args.repo)
            seen_tags = {
                str(rel.get("tag_name") or "").strip()
                for rel in recent
                if isinstance(rel, dict) and not rel.get("draft")
            }
            missing_tags = [t for t in tags if t not in seen_tags]
            recent_max = extract_max_build_from_releases(recent)
            tag_max = query_max_prev_build(args.repo, missing_tags) if missing_tags else 1
            prev_build = max(recent_max, tag_max)
            prev_release_tag = resolve_prev_release_tag(
                recent,
                channel=args.channel or "stable",
                target_tag=args.target_tag,
            )
        else:
            prev_build = query_max_prev_build(args.repo, tags)
    else:
        prev_build = 1

    build_number = resolve_build_number(args.run_number, prev_build)
    if args.github_output:
        write_github_output(
            Path(args.github_output),
            build_number,
            prev_build,
            prev_release_tag=prev_release_tag,
        )
    extra = f" prev_release_tag={prev_release_tag!r}" if prev_release_tag is not None else ""
    print(
        f"[build-number] prev_build={prev_build} run_number={args.run_number} -> build_number={build_number}{extra}",
        file=sys.stderr,
    )
    print(build_number)
    return 0


if __name__ == "__main__":
    sys.exit(main())
