#!/usr/bin/env python3
"""Safe, guarded CLI to purge online exam `.zip` resources from Cloudflare R2 (`exercises/`).

Safety guarantees:
  - Strictly enforces `--prefix` starting with `exercises/` so `releases/` installer
    mirrors and any other bucket prefixes can NEVER be deleted.
  - Defaults to `--dry-run`; actual deletion requires explicit `--apply`.
  - Optionally clears local VPS online bank / feed / exercise catalog data with
    `--also-purge-local-online-data`.
  - Never prints secret values or credentials.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server import r2_storage, secret_vault  # noqa: E402

SAFE_PREFIX = "exercises/"
REQUIRED_R2_ENV = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
)


def validate_safe_prefix(prefix: str) -> str:
    """Validate that prefix strictly targets `exercises/` and has no traversal."""
    cleaned = str(prefix or "").strip().lstrip("/")
    if not cleaned:
        raise ValueError("Refusing empty prefix: must start with 'exercises/'")
    if ".." in cleaned or "\\" in cleaned:
        raise ValueError(f"Refusing unsafe prefix with traversal characters: {cleaned!r}")
    if not cleaned.startswith(SAFE_PREFIX):
        raise ValueError(
            f"Refusing prefix {cleaned!r}: only objects under '{SAFE_PREFIX}' may be purged "
            "(releases/ is strictly protected)."
        )
    return cleaned


def missing_r2_env_vars(env: Optional[dict[str, str]] = None) -> list[str]:
    source = os.environ if env is None else env
    return [name for name in REQUIRED_R2_ENV if not str(source.get(name) or "").strip()]


def purge_local_online_data(data_dir: Path, generated_dir: Optional[Path] = None) -> dict[str, Any]:
    """Remove local VPS online bank, feed, exercise catalog, and generated paper zips."""
    removed_files = 0
    removed_dirs = 0
    cleaned_paths: list[str] = []

    data_root = Path(data_dir)
    for rel in ("online_bank", "online_feed", "exercises"):
        target = data_root / rel
        if target.is_dir():
            for child in list(target.rglob("*")):
                if child.is_file() or child.is_symlink():
                    removed_files += 1
            shutil.rmtree(target)
            target.mkdir(parents=True, exist_ok=True)
            removed_dirs += 1
            cleaned_paths.append(str(target))

    catalog_file = data_root / "exercise_catalog.json"
    if catalog_file.is_file():
        catalog_file.unlink()
        removed_files += 1
        cleaned_paths.append(str(catalog_file))

    if generated_dir is not None:
        gen_root = Path(generated_dir)
        if gen_root.is_dir():
            for item in list(gen_root.iterdir()):
                if item.is_file() and (item.suffix == ".zip" or item.name == "index.json"):
                    item.unlink()
                    removed_files += 1
                    cleaned_paths.append(str(item))

    return {
        "ok": True,
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "cleaned_paths": cleaned_paths,
    }


def purge_r2_exercises(
    client: r2_storage.R2StorageClient,
    *,
    prefix: str = SAFE_PREFIX,
    apply: bool = False,
) -> dict[str, Any]:
    safe_prefix = validate_safe_prefix(prefix)
    if not client.is_configured():
        return {
            "ok": False,
            "reason": "not_configured",
            "prefix": safe_prefix,
            "bucket": client.bucket,
            "missing_env": missing_r2_env_vars(),
            "found": 0,
            "deleted": 0,
            "failed": 0,
            "keys": [],
        }

    all_keys = client.list_objects(prefix=safe_prefix)
    keys = [k for k in all_keys if k.startswith(SAFE_PREFIX)]
    if not apply:
        return {
            "ok": True,
            "mode": "dry-run",
            "prefix": safe_prefix,
            "bucket": client.bucket,
            "found": len(keys),
            "deleted": 0,
            "failed": 0,
            "keys": keys,
        }

    deleted = 0
    failed = 0
    failed_keys: list[str] = []
    for key in keys:
        if not key.startswith(SAFE_PREFIX):
            continue
        if client.delete_object(key):
            deleted += 1
        else:
            failed += 1
            failed_keys.append(key)

    return {
        "ok": failed == 0,
        "mode": "apply",
        "prefix": safe_prefix,
        "bucket": client.bucket,
        "found": len(keys),
        "deleted": deleted,
        "failed": failed,
        "keys": keys,
        "failed_keys": failed_keys,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely list or purge online exam resources under exercises/ in Cloudflare R2."
    )
    parser.add_argument(
        "--prefix",
        default=SAFE_PREFIX,
        help="R2 key prefix to purge (must start with 'exercises/').",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="List matching objects without deleting anything (default).",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete matching objects under exercises/.",
    )
    parser.add_argument(
        "--allow-unconfigured",
        action="store_true",
        help="Exit 0 instead of non-zero when R2 credentials are not configured.",
    )
    parser.add_argument(
        "--also-purge-local-online-data",
        action="store_true",
        help="Also clear local online_bank, online_feed, exercise_catalog, exercises, and generated zips.",
    )
    parser.add_argument(
        "--data-dir",
        default=str(REPO_ROOT / "server" / "data"),
        help="Local VPS server data directory.",
    )
    parser.add_argument(
        "--generated-dir",
        default=str(REPO_ROOT / "server" / "generated_papers"),
        help="Local VPS generated_papers directory.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    try:
        secret_vault.load_runtime_env()
    except Exception as exc:
        print(f"[purge-r2] load_runtime_env skipped: {exc}", flush=True)

    args = build_parser().parse_args(argv)
    try:
        safe_prefix = validate_safe_prefix(args.prefix)
    except ValueError as exc:
        print(f"[purge-r2] ERROR: {exc}", file=sys.stderr, flush=True)
        return 2

    client = r2_storage.get_r2_client()
    result = purge_r2_exercises(client, prefix=safe_prefix, apply=bool(args.apply))

    if result.get("reason") == "not_configured":
        missing = result.get("missing_env") or list(REQUIRED_R2_ENV)
        print(
            f"[purge-r2] R2 is not configured (bucket={client.bucket!r}); "
            f"missing env vars: {', '.join(missing)}. No R2 objects were modified.",
            flush=True,
        )
        r2_exit = 0 if args.allow_unconfigured else 1
    else:
        print(
            f"[purge-r2] mode={result['mode']} bucket={result['bucket']} "
            f"prefix={result['prefix']} found={result['found']} "
            f"deleted={result['deleted']} failed={result['failed']}",
            flush=True,
        )
        for key in result["keys"][:50]:
            print(f"  - {key}", flush=True)
        if len(result["keys"]) > 50:
            print(f"  ... ({len(result['keys']) - 50} more)", flush=True)
        if result.get("failed_keys"):
            print(
                f"[purge-r2] ERROR: failed to delete {len(result['failed_keys'])} object(s)",
                file=sys.stderr,
                flush=True,
            )
        r2_exit = 0 if result["ok"] else 1

    if args.also_purge_local_online_data:
        if not args.apply:
            print(
                "[purge-r2] dry-run: skipping local online data purge "
                f"({args.data_dir}, {args.generated_dir}); pass --apply to delete.",
                flush=True,
            )
        else:
            local_res = purge_local_online_data(Path(args.data_dir), Path(args.generated_dir))
            print(
                f"[purge-r2] local purge done: removed_files={local_res['removed_files']} "
                f"removed_dirs={local_res['removed_dirs']}",
                flush=True,
            )

    return r2_exit


if __name__ == "__main__":
    raise SystemExit(main())
