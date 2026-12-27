#!/usr/bin/env python3
"""Resolve OpenCELST release channel, display version, PE numeric version, and tag.

Rules:
  - Stable releases use plain semver (e.g. `0.0.1`, `1.1.2`) on the rolling
    `latest` GitHub Release (non-prerelease).
  - Preview releases carry an `-alpha` suffix (e.g. `1.1.2-alpha`) and route to
    the dedicated `preview` GitHub Release marked as Pre-release.
  - Passing a prerelease version (e.g. `1.1.2-alpha`) automatically routes to
    the `preview` channel even if `--channel stable` is passed, preventing an
    alpha build from ever overwriting `latest`.

Usage:
  python3 tools/release_channel.py \
    --version "1.1.2" \
    --channel "preview" \
    --github-output "$GITHUB_OUTPUT"
"""
from __future__ import annotations

import argparse
import json
import sys
import re
from pathlib import Path

DEFAULT_VERSION = "0.0.1"
DEFAULT_CHANNEL = "stable"
SEMVER_RE = re.compile(r"^v?(\d+\.\d+\.\d+)(?:-([0-9A-Za-z.-]+))?$")


def resolve_release_target(version: str = "", channel: str = DEFAULT_CHANNEL) -> dict[str, object]:
    """Return normalized release metadata for CI builds and GitHub Releases."""
    raw_ver = (version or "").strip() or DEFAULT_VERSION
    raw_ch = (channel or "").strip().lower() or DEFAULT_CHANNEL

    if raw_ch not in ("stable", "preview"):
        raise ValueError(f"Unsupported release channel: {channel!r} (expected 'stable' or 'preview')")

    m = SEMVER_RE.match(raw_ver)
    if not m:
        raise ValueError(
            f"Invalid semantic version: {version!r} (expected X.Y.Z or X.Y.Z-alpha)"
        )

    numeric_version = m.group(1)
    prerelease = m.group(2)

    is_preview = (raw_ch == "preview") or (prerelease is not None)
    if is_preview:
        if prerelease is None or prerelease.lower() in ("preview", "pre"):
            app_version = f"{numeric_version}-alpha"
        elif prerelease.lower().startswith("alpha"):
            app_version = f"{numeric_version}-{prerelease}"
        else:
            app_version = f"{numeric_version}-alpha.{prerelease}"
        return {
            "channel": "preview",
            "app_version": app_version,
            "numeric_version": numeric_version,
            "release_tag": "preview",
            "is_prerelease": True,
        }

    return {
        "channel": "stable",
        "app_version": numeric_version,
        "numeric_version": numeric_version,
        "release_tag": "latest",
        "is_prerelease": False,
    }


def write_github_output(path: Path, target: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_pre = "true" if bool(target["is_prerelease"]) else "false"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"channel={target['channel']}\n")
        fh.write(f"app_version={target['app_version']}\n")
        fh.write(f"numeric_version={target['numeric_version']}\n")
        fh.write(f"release_tag={target['release_tag']}\n")
        fh.write(f"is_prerelease={is_pre}\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Resolve OpenCELST release channel and version")
    ap.add_argument("--version", default="", help="Semantic version override (defaults to 0.0.1)")
    ap.add_argument("--channel", default=DEFAULT_CHANNEL, help="Release channel: stable or preview")
    ap.add_argument("--github-output", default=None, help="Optional path to append GITHUB_OUTPUT key=value pairs")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    target = resolve_release_target(version=args.version, channel=args.channel)
    if args.github_output:
        write_github_output(Path(args.github_output), target)
    print(json.dumps(target, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
