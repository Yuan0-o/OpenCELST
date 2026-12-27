#!/usr/bin/env python3
"""Resolve a strictly monotonic internal build number for OpenCELST releases.

The user-facing semantic version stays at `0.0.1`, while every CI build gets a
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
import re
import subprocess
import sys
from pathlib import Path

MIN_BUILD_NUMBER = 2
MAX_BUILD_NUMBER = 65000  # Fits Windows 16-bit PE FilePrivatePart (0..65535)

MARKER_RE = re.compile(r"<!--\s*opencelst-build-number:(\d+)\s*-->")
FALLBACK_RE = re.compile(r"\bBuild\s*#(\d+)\b", re.IGNORECASE)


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


def write_github_output(path: Path, build_number: int, prev_build: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"build_number={build_number}\n")
        fh.write(f"prev_build_number={prev_build}\n")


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
    ap.add_argument("--github-output", default=None, help="Optional path to append GITHUB_OUTPUT key=value pairs")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.prev_build is not None:
        prev_build = args.prev_build
    elif args.prev_notes is not None:
        prev_build = extract_prev_build_from_notes(args.prev_notes)
    elif args.repo:
        tags = args.release_tags or ["latest", "preview"]
        prev_build = query_max_prev_build(args.repo, tags)
    else:
        prev_build = 1

    build_number = resolve_build_number(args.run_number, prev_build)
    if args.github_output:
        write_github_output(Path(args.github_output), build_number, prev_build)
    print(f"[build-number] prev_build={prev_build} run_number={args.run_number} -> build_number={build_number}", file=sys.stderr)
    print(build_number)
    return 0


if __name__ == "__main__":
    sys.exit(main())
