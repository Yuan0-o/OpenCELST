#!/usr/bin/env python3
"""Resolve OpenCELST release channel, display version, PE numeric version, tag, and Build-ID.

Rules:
  - Preview/alpha releases share the single rolling `preview` GitHub Release
    (marked as Pre-release; new builds replace old builds) with an `-alpha`
    version suffix (e.g. `1.0.0-alpha`) and a `P<UTC>` Build-ID.
  - Each stable version gets its own dedicated official GitHub Release tagged
    `vX.Y.Z` (e.g. `v1.0.0`, `v1.1.2`, non-prerelease, marked Latest) with an
    `R<UTC>` Build-ID.
  - Regular branch pushes (`event_name=push`, non-tag ref) automatically route
    to `preview` while still deploying production Web/VPS on `refs/heads/main`.
  - Tag pushes (`event_name=push`, `refs/tags/vX.Y.Z`) use the tag as the
    version source and route to `stable` (unless the tag has a prerelease suffix).
  - Passing a prerelease version (e.g. `1.1.2-alpha`) automatically routes to
    `preview` even if `--channel stable` is passed, preventing an alpha build
    from ever creating or overwriting an official stable release.

Usage:
  python3 tools/release_channel.py \
    --version "1.0.0" \
    --channel "preview" \
    --event-name "workflow_dispatch" \
    --ref "refs/heads/main" \
    --github-output "$GITHUB_OUTPUT"
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import re
import sys
from pathlib import Path

DEFAULT_VERSION = "0.0.1"
DEFAULT_CHANNEL = "stable"
SEMVER_RE = re.compile(r"^v?(\d+\.\d+\.\d+)(?:-([0-9A-Za-z.-]+))?$")
BUILD_ID_RE = re.compile(r"^([RP])(\d{12}|\d{14})$")


def format_build_id(*, is_preview: bool, now: datetime | None = None) -> str:
    prefix = "P" if is_preview else "R"
    dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return f"{prefix}{dt.strftime('%Y%m%d%H%M%S')}"


def next_patch_version(base_version: str) -> str:
    """Increment X.Y.Z by +0.0.1 with base-10 carry (1.0.9 -> 1.1.0, 1.9.9 -> 2.0.0)."""
    m = SEMVER_RE.match((base_version or "").strip())
    if not m:
        raise ValueError(f"Invalid semantic version for increment: {base_version!r}")
    major, minor, patch = (int(x) for x in m.group(1).split("."))
    patch += 1
    if patch >= 10:
        patch = 0
        minor += 1
    if minor >= 10:
        minor = 0
        major += 1
    return f"{major}.{minor}.{patch}"


def read_repo_base_version(repo_root: Path) -> str:
    """Read base stable version from latest `vX.Y.Z` git tag, falling back to `pubspec.yaml`."""
    import subprocess

    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_root), "tag", "--list", "v*.*.*", "--sort=-v:refname"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            m = re.fullmatch(r"v(\d+\.\d+\.\d+)", line.strip())
            if m:
                return m.group(1)
    except Exception:
        pass
    pub = repo_root / "pubspec.yaml"
    if pub.is_file():
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", pub.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return DEFAULT_VERSION


def resolve_release_target(
    version: str = "",
    channel: str = "",
    *,
    event_name: str = "",
    ref: str = "",
    build_id: str = "",
    auto_next_from_repo: bool = False,
    repo_root: Path | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Return normalized release metadata for CI builds and GitHub Releases."""
    ev = (event_name or "").strip().lower()
    ref_str = (ref or "").strip()
    explicit_ch = (channel or "").strip().lower()
    if explicit_ch == "alpha":
        explicit_ch = "preview"

    if ev == "push" and ref_str.startswith("refs/tags/"):
        raw_ver = ref_str[len("refs/tags/"):].strip() or DEFAULT_VERSION
        raw_ch = "stable"
    elif ev == "push" and not explicit_ch:
        raw_ver = (version or "").strip()
        raw_ch = "preview"
    else:
        raw_ver = (version or "").strip()
        raw_ch = explicit_ch or DEFAULT_CHANNEL

    if not raw_ver and raw_ch == "preview" and auto_next_from_repo:
        base = read_repo_base_version(repo_root or Path.cwd())
        raw_ver = f"{next_patch_version(base)}-alpha"
    elif not raw_ver:
        raw_ver = DEFAULT_VERSION

    if raw_ch not in ("stable", "preview"):
        raise ValueError(f"Unsupported release channel: {channel!r} (expected 'stable' or 'preview')")

    m = SEMVER_RE.match(raw_ver)
    if not m:
        raise ValueError(
            f"Invalid semantic version: {raw_ver!r} (expected X.Y.Z or X.Y.Z-alpha)"
        )

    numeric_version = m.group(1)
    prerelease = m.group(2)

    is_preview = (raw_ch == "preview") or (prerelease is not None)
    deploy_production = (not is_preview) or (ev == "push" and ref_str == "refs/heads/main")

    expected_prefix = "P" if is_preview else "R"
    raw_bid = (build_id or "").strip()
    if raw_bid:
        bid_match = BUILD_ID_RE.match(raw_bid)
        if not bid_match:
            raise ValueError(
                f"Invalid build_id: {build_id!r} (expected P/R followed by 12 or 14 UTC digits)"
            )
        if bid_match.group(1) != expected_prefix:
            raise ValueError(
                f"build_id prefix mismatch for channel {'preview' if is_preview else 'stable'}: "
                f"expected {expected_prefix!r}, got {bid_match.group(1)!r}"
            )
        resolved_build_id = raw_bid
    else:
        resolved_build_id = format_build_id(is_preview=is_preview, now=now)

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
            "build_id": resolved_build_id,
            "deploy_production": deploy_production,
        }

    return {
        "channel": "stable",
        "app_version": numeric_version,
        "numeric_version": numeric_version,
        "release_tag": f"v{numeric_version}",
        "is_prerelease": False,
        "build_id": resolved_build_id,
        "deploy_production": True,
    }


def write_github_output(path: Path, target: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_pre = "true" if bool(target["is_prerelease"]) else "false"
    deploy_prod = "true" if bool(target.get("deploy_production", not bool(target["is_prerelease"]))) else "false"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"channel={target['channel']}\n")
        fh.write(f"app_version={target['app_version']}\n")
        fh.write(f"numeric_version={target['numeric_version']}\n")
        fh.write(f"release_tag={target['release_tag']}\n")
        fh.write(f"is_prerelease={is_pre}\n")
        fh.write(f"build_id={target['build_id']}\n")
        fh.write(f"deploy_production={deploy_prod}\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Resolve OpenCELST release channel and version")
    ap.add_argument("--version", default="", help="Semantic version override (defaults to 0.0.1)")
    ap.add_argument("--channel", default="", help="Release channel: stable, preview, or alpha")
    ap.add_argument("--event-name", default="", help="GitHub Actions event name (e.g. push, workflow_dispatch)")
    ap.add_argument("--ref", default="", help="GitHub Actions git ref (e.g. refs/heads/main, refs/tags/v1.0.0)")
    ap.add_argument("--build-id", default="", help="Optional explicit P/R UTC Build-ID override")
    ap.add_argument(
        "--auto-next-from-repo",
        action="store_true",
        help="When version is omitted on preview/alpha, auto-compute latest_stable + 0.0.1 (base-10 carry)",
    )
    ap.add_argument("--repo-root", default="", help="Optional repo root for --auto-next-from-repo")
    ap.add_argument("--github-output", default=None, help="Optional path to append GITHUB_OUTPUT key=value pairs")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    target = resolve_release_target(
        version=args.version,
        channel=args.channel,
        event_name=args.event_name,
        ref=args.ref,
        build_id=args.build_id,
        auto_next_from_repo=bool(args.auto_next_from_repo),
        repo_root=Path(args.repo_root) if args.repo_root else None,
    )
    if args.github_output:
        write_github_output(Path(args.github_output), target)
    print(json.dumps(target, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
