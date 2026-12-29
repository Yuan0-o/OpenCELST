#!/usr/bin/env python3
"""Fetch external binary resources for OpenCELST from Yuan0-o/OpenCELST-resources.

Pure Python 3 standard library implementation (works on Linux, MacOS, Windows, and VPS).
Verifies every file against manifest.json (byte size + SHA-256) and writes atomically.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Iterable

DEFAULT_REPO = "Yuan0-o/OpenCELST-resources"
DEFAULT_REF = "main"
ALLOWED_TOKEN_HOSTS = frozenset(
    {"api.github.com", "github.com", "codeload.github.com", "raw.githubusercontent.com"}
)
GROUP_ALIASES: dict[str, tuple[str, ...]] = {
    "app": ("fonts", "brand", "audio"),
    "all": ("fonts", "brand", "audio", "server", "docs"),
}
ALLOWED_PREFIXES: tuple[str, ...] = (
    "assets/fonts/",
    "assets/brand/",
    "assets/audio/",
    "server/assets/",
    "docs/ui-preview/",
)
ROOT_DIR = Path(__file__).resolve().parent.parent


def expand_groups(raw_groups: str) -> list[str]:
    """Expand comma-separated group names and aliases while preserving order."""
    result: list[str] = []
    seen: set[str] = set()
    known = set(GROUP_ALIASES["all"])
    tokens = [t.strip() for t in (raw_groups or "").split(",") if t.strip()]
    if not tokens:
        raise ValueError("At least one resource group must be specified.")
    for token in tokens:
        if token in GROUP_ALIASES:
            expanded = GROUP_ALIASES[token]
        elif token in known:
            expanded = (token,)
        else:
            valid = ", ".join(sorted(known | set(GROUP_ALIASES)))
            raise ValueError(f"Unknown resource group {token!r} (valid: {valid})")
        for g in expanded:
            if g not in seen:
                seen.add(g)
                result.append(g)
    return result


def validate_rel_path(rel_path: str) -> str:
    """Validate that a manifest path is a safe POSIX relative path under ALLOWED_PREFIXES."""
    if not isinstance(rel_path, str) or not rel_path:
        raise ValueError(f"Invalid empty resource path: {rel_path!r}")
    if "\\" in rel_path or rel_path.startswith("/") or "\x00" in rel_path:
        raise ValueError(f"Unsafe resource path: {rel_path!r}")
    norm = posixpath.normpath(rel_path)
    if norm != rel_path or norm == "." or norm.startswith("..") or "/../" in f"/{norm}/":
        raise ValueError(f"Path traversal rejected: {rel_path!r}")
    if not any(norm.startswith(prefix) for prefix in ALLOWED_PREFIXES):
        raise ValueError(f"Resource path outside allowed prefixes: {rel_path!r}")
    return norm


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def write_atomic(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def load_and_select_entries(manifest_data: dict, groups: Iterable[str]) -> list[dict]:
    if not isinstance(manifest_data, dict):
        raise ValueError("manifest.json must be a JSON object")
    all_groups = manifest_data.get("groups")
    if not isinstance(all_groups, dict):
        raise ValueError("manifest.json missing 'groups' object")
    selected: list[dict] = []
    seen_paths: set[str] = set()
    for group in groups:
        entries = all_groups.get(group)
        if not isinstance(entries, list):
            raise ValueError(f"manifest.json missing group {group!r}")
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid manifest entry in group {group!r}: {entry!r}")
            rel = validate_rel_path(entry.get("path", ""))
            size = entry.get("size")
            expected_sha = str(entry.get("sha256", "")).lower()
            if not isinstance(size, int) or size < 0:
                raise ValueError(f"Invalid size for {rel}: {size!r}")
            if len(expected_sha) != 64 or any(c not in "0123456789abcdef" for c in expected_sha):
                raise ValueError(f"Invalid sha256 for {rel}: {expected_sha!r}")
            if rel not in seen_paths:
                seen_paths.add(rel)
                selected.append({"path": rel, "size": size, "sha256": expected_sha})
    return selected


def _verify_payload(rel: str, data: bytes, expected_size: int, expected_sha: str) -> None:
    if len(data) != expected_size:
        raise ValueError(
            f"Size mismatch for {rel}: expected {expected_size} bytes, got {len(data)}"
        )
    actual_sha = sha256_bytes(data)
    if actual_sha != expected_sha:
        raise ValueError(
            f"SHA-256 mismatch for {rel}: expected {expected_sha}, got {actual_sha}"
        )


def _is_target_valid(target: Path, expected_size: int, expected_sha: str) -> bool:
    if not target.is_file():
        return False
    try:
        if target.stat().st_size != expected_size:
            return False
        return sha256_file(target) == expected_sha
    except OSError:
        return False


_TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s'\"]+")


def _sanitize_error(msg: str) -> str:
    """Redact pre-signed query tokens so they never leak into logs."""
    return _TOKEN_QUERY_RE.sub(r"\1***", msg)


def build_archive_url(repo: str, ref: str, token: str = "") -> str:
    """Return the GitHub tarball URL appropriate for authenticated or public access."""
    if token.strip():
        return f"https://api.github.com/repos/{repo}/tarball/{ref}"
    return f"https://github.com/{repo}/archive/{ref}.tar.gz"


def download_archive(url: str, retries: int = 3, *, token: str | None = None) -> bytes:
    """Download a .tar.gz archive with retries.

    IMPORTANT: Intentionally does NOT read GITHUB_TOKEN / GH_TOKEN because a
    workflow's default token is scoped only to the calling repository and can
    trigger HTTP 401/404 against another repository. Only uses
    OPENCELST_RESOURCES_TOKEN when explicitly provided for allowed GitHub hosts.
    """
    headers = {"User-Agent": "OpenCELST-Resource-Fetcher/1.0"}
    resolved_token = (
        os.environ.get("OPENCELST_RESOURCES_TOKEN", "").strip()
        if token is None
        else token.strip()
    )
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "api.github.com":
        headers["Accept"] = "application/vnd.github+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    if resolved_token and host in ALLOWED_TOKEN_HOSTS:
        headers["Authorization"] = f"Bearer {resolved_token}"

    last_err: str | None = None
    backoffs = (2, 4)
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=120) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp.headers, None)
                return resp.read()
        except urllib.error.HTTPError as exc:
            err_msg = _sanitize_error(str(exc))
            if exc.code in (401, 403, 404):
                hint = ""
                if not resolved_token:
                    hint = " (if the repository is private, set OPENCELST_RESOURCES_TOKEN or pass --source-dir)"
                elif exc.code in (401, 403):
                    hint = " (verify OPENCELST_RESOURCES_TOKEN validity and Contents read permission)"
                raise RuntimeError(
                    f"Failed to download {_sanitize_error(url)}: {err_msg}{hint}"
                ) from exc
            last_err = err_msg
            if attempt < retries:
                delay = backoffs[min(attempt - 1, len(backoffs) - 1)]
                print(
                    f"[resources] Download attempt {attempt}/{retries} failed ({err_msg}); retrying in {delay}s...",
                    file=sys.stderr,
                )
                time.sleep(delay)
        except Exception as exc:
            err_msg = _sanitize_error(str(exc))
            last_err = err_msg
            if attempt < retries:
                delay = backoffs[min(attempt - 1, len(backoffs) - 1)]
                print(
                    f"[resources] Download attempt {attempt}/{retries} failed ({err_msg}); retrying in {delay}s...",
                    file=sys.stderr,
                )
                time.sleep(delay)
    raise RuntimeError(f"Failed to download {_sanitize_error(url)} after {retries} attempts: {last_err}")


def sync_from_source_dir(
    root: Path,
    source_dir: Path,
    groups: list[str],
    *,
    force: bool = False,
    verify_only: bool = False,
) -> dict[str, int]:
    manifest_path = source_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing manifest.json in {source_dir}")
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = load_and_select_entries(manifest_data, groups)

    synced = 0
    cached = 0
    total_bytes = 0
    for entry in entries:
        rel = entry["path"]
        size = entry["size"]
        expected_sha = entry["sha256"]
        target = root / rel
        total_bytes += size

        if verify_only:
            if not _is_target_valid(target, size, expected_sha):
                raise ValueError(f"Verification failed for {target} (missing or checksum mismatch)")
            cached += 1
            continue

        if not force and _is_target_valid(target, size, expected_sha):
            cached += 1
            continue

        src = source_dir / rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing resource in source dir: {src}")
        data = src.read_bytes()
        _verify_payload(rel, data, size, expected_sha)
        write_atomic(target, data)
        synced += 1

    return {"synced": synced, "cached": cached, "total_bytes": total_bytes}


def sync_from_archive_bytes(
    root: Path,
    archive_bytes: bytes,
    groups: list[str],
    *,
    force: bool = False,
    verify_only: bool = False,
) -> dict[str, int]:
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        members: dict[str, tarfile.TarInfo] = {}
        for member in tf.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/", 1)
            rel = parts[1] if len(parts) == 2 else parts[0]
            members[rel] = member

        manifest_member = members.get("manifest.json")
        if manifest_member is None:
            raise FileNotFoundError("Archive missing manifest.json")
        manifest_fh = tf.extractfile(manifest_member)
        if manifest_fh is None:
            raise FileNotFoundError("Could not read manifest.json from archive")
        manifest_data = json.loads(manifest_fh.read().decode("utf-8"))
        entries = load_and_select_entries(manifest_data, groups)

        synced = 0
        cached = 0
        total_bytes = 0
        for entry in entries:
            rel = entry["path"]
            size = entry["size"]
            expected_sha = entry["sha256"]
            target = root / rel
            total_bytes += size

            if verify_only:
                if not _is_target_valid(target, size, expected_sha):
                    raise ValueError(f"Verification failed for {target} (missing or checksum mismatch)")
                cached += 1
                continue

            if not force and _is_target_valid(target, size, expected_sha):
                cached += 1
                continue

            member = members.get(rel)
            if member is None:
                raise FileNotFoundError(f"Archive missing expected resource: {rel}")
            fh = tf.extractfile(member)
            if fh is None:
                raise FileNotFoundError(f"Could not extract resource from archive: {rel}")
            data = fh.read()
            _verify_payload(rel, data, size, expected_sha)
            write_atomic(target, data)
            synced += 1

    return {"synced": synced, "cached": cached, "total_bytes": total_bytes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch external binary resources for OpenCELST."
    )
    parser.add_argument("--root", type=Path, default=ROOT_DIR, help="OpenCELST repo root")
    parser.add_argument(
        "--repo",
        default=os.environ.get("OPENCELST_RESOURCES_REPO", DEFAULT_REPO),
        help="GitHub OWNER/REPO for resources",
    )
    parser.add_argument(
        "--ref",
        default=os.environ.get("OPENCELST_RESOURCES_REF", DEFAULT_REF),
        help="Git ref (branch, tag, or SHA)",
    )
    parser.add_argument(
        "--groups",
        default="app",
        help="Comma-separated resource groups or aliases (app, all, fonts, brand, audio, server, docs)",
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Optional local directory containing manifest.json and resources",
    )
    parser.add_argument(
        "--archive-url",
        default=None,
        help="Optional override URL for .tar.gz resource archive",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite local files even if SHA-256 already matches",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify local files exist and match manifest SHA-256 without writing",
    )
    args = parser.parse_args(argv)

    try:
        groups = expand_groups(args.groups)
        root = args.root.resolve()
        if args.source_dir is not None:
            stats = sync_from_source_dir(
                root,
                args.source_dir.resolve(),
                groups,
                force=args.force,
                verify_only=args.verify_only,
            )
            source_label = f"dir:{args.source_dir}"
        else:
            token = os.environ.get("OPENCELST_RESOURCES_TOKEN", "").strip()
            archive_url = args.archive_url or build_archive_url(args.repo, args.ref, token=token)
            archive_bytes = download_archive(archive_url, token=token)
            stats = sync_from_archive_bytes(
                root,
                archive_bytes,
                groups,
                force=args.force,
                verify_only=args.verify_only,
            )
            source_label = args.archive_url or f"repo={args.repo} ref={args.ref}"
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"[resources OK] {source_label} groups={','.join(groups)} "
        f"synced={stats['synced']} cached={stats['cached']} total_bytes={stats['total_bytes']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
