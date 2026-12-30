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
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server import r2_storage, secret_vault  # noqa: E402

SAFE_PREFIX = "exercises/"
BACKUP_MANIFEST_NAME = "backup_manifest.json"
REQUIRED_R2_ENV = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
)
_MANAGED_BANK_RE = re.compile(r"^bank-\d{3}(?:-part_[abc])?(?:\.zip)?$")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_managed_resource_name(name: str) -> bool:
    base = Path(str(name or "").strip()).name
    if not base:
        return False
    if _MANAGED_BANK_RE.match(base):
        return True
    if base.startswith("online-2026-12-29-") or base.startswith("ci-verify-"):
        return True
    return False


def _validate_safe_rel_path(rel: str) -> Path:
    raw = str(rel or "").strip()
    if not raw or "\\" in raw or raw.startswith("/"):
        raise ValueError(f"Refusing unsafe relative path: {rel!r}")
    p = Path(raw)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"Refusing unsafe relative path: {rel!r}")
    if not p.parts:
        raise ValueError(f"Refusing empty relative path: {rel!r}")
    return p


def _validate_backup_dir(
    backup_dir: Path,
    data_dir: Path,
    generated_dir: Optional[Path] = None,
) -> Path:
    backup_root = Path(backup_dir).resolve()
    data_root = Path(data_dir).resolve()
    if backup_root == data_root:
        raise ValueError(f"Refusing backup_dir equal to data_dir: {backup_root}")

    protected_dirs = [
        data_root / "online_bank",
        data_root / "online_feed",
        data_root / "exercises",
    ]
    if generated_dir is not None:
        protected_dirs.append(Path(generated_dir).resolve())

    for protected in protected_dirs:
        if backup_root == protected or protected in backup_root.parents:
            raise ValueError(
                f"Refusing backup_dir inside purged directory {protected}: {backup_root}"
            )
    return backup_root


def _write_bytes_atomic(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, dst)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _content_type_for_key(key: str) -> str:
    lower = key.lower()
    if lower.endswith(".zip"):
        return "application/zip"
    if lower.endswith(".json"):
        return "application/json"
    return "application/octet-stream"


def _is_within_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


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


def backup_online_resources(
    client: r2_storage.R2StorageClient,
    *,
    backup_dir: Path,
    data_dir: Path,
    generated_dir: Optional[Path] = None,
    prefix: str = SAFE_PREFIX,
    include_local: bool = True,
    include_r2: bool = True,
) -> dict[str, Any]:
    """Create a SHA-256 verified snapshot of local online data and R2 `exercises/` objects."""
    safe_prefix = validate_safe_prefix(prefix)
    backup_root = _validate_backup_dir(backup_dir, data_dir, generated_dir)
    if backup_root.exists() and any(backup_root.iterdir()):
        raise ValueError(f"Refusing to overwrite non-empty backup directory: {backup_root}")
    backup_root.mkdir(parents=True, exist_ok=True)

    data_root = Path(data_dir).resolve()
    gen_root = Path(generated_dir).resolve() if generated_dir is not None else None

    local_files: list[dict[str, Any]] = []
    custom_local_files: list[str] = []
    custom_catalog_ids: list[str] = []

    if include_local:
        for rel in ("online_bank", "online_feed", "exercises"):
            src_dir = data_root / rel
            if not src_dir.is_dir():
                continue
            for child in sorted(src_dir.rglob("*")):
                if not child.is_file() or child.is_symlink():
                    continue
                rel_path = child.relative_to(data_root).as_posix()
                _validate_safe_rel_path(rel_path)
                backup_rel = f"local/data/{rel_path}"
                data_bytes = child.read_bytes()
                _write_bytes_atomic(backup_root / backup_rel, data_bytes)
                is_custom = not _is_managed_resource_name(child.name)
                if is_custom and child.suffix.lower() == ".zip":
                    custom_local_files.append(f"data/{rel_path}")
                local_files.append(
                    {
                        "target": "data",
                        "rel_path": rel_path,
                        "backup_rel": backup_rel,
                        "size": len(data_bytes),
                        "sha256": _sha256_bytes(data_bytes),
                        "is_custom": is_custom,
                    }
                )

        catalog_file = data_root / "exercise_catalog.json"
        if catalog_file.is_file() and not catalog_file.is_symlink():
            raw_cat = catalog_file.read_bytes()
            backup_rel = "local/data/exercise_catalog.json"
            _write_bytes_atomic(backup_root / backup_rel, raw_cat)
            local_files.append(
                {
                    "target": "data",
                    "rel_path": "exercise_catalog.json",
                    "backup_rel": backup_rel,
                    "size": len(raw_cat),
                    "sha256": _sha256_bytes(raw_cat),
                    "is_custom": False,
                }
            )
            try:
                parsed = json.loads(raw_cat.decode("utf-8"))
                items = parsed.get("items") if isinstance(parsed, dict) else []
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        item_id = str(item.get("id") or "").strip()
                        if item_id and not _is_managed_resource_name(item_id):
                            custom_catalog_ids.append(item_id)
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass

        if gen_root is not None and gen_root.is_dir():
            for child in sorted(gen_root.iterdir()):
                if not child.is_file() or child.is_symlink():
                    continue
                if child.suffix != ".zip" and child.name != "index.json":
                    continue
                rel_path = child.name
                _validate_safe_rel_path(rel_path)
                backup_rel = f"local/generated_papers/{rel_path}"
                data_bytes = child.read_bytes()
                _write_bytes_atomic(backup_root / backup_rel, data_bytes)
                is_custom = child.suffix == ".zip" and not _is_managed_resource_name(child.name)
                if is_custom:
                    custom_local_files.append(f"generated_papers/{rel_path}")
                local_files.append(
                    {
                        "target": "generated_papers",
                        "rel_path": rel_path,
                        "backup_rel": backup_rel,
                        "size": len(data_bytes),
                        "sha256": _sha256_bytes(data_bytes),
                        "is_custom": is_custom,
                    }
                )

    r2_objects: list[dict[str, Any]] = []
    custom_r2_keys: list[str] = []
    failed_r2_keys: list[str] = []
    r2_configured = bool(client.is_configured())

    if include_r2 and r2_configured:
        all_keys = client.list_objects(prefix=safe_prefix)
        keys = [k for k in all_keys if k.startswith(SAFE_PREFIX)]
        for key in sorted(keys):
            _validate_safe_rel_path(key)
            blob = client.download_bytes(key)
            if blob is None:
                failed_r2_keys.append(key)
                continue
            backup_rel = f"r2/{key}"
            _write_bytes_atomic(backup_root / backup_rel, blob)
            is_custom = not _is_managed_resource_name(key)
            if is_custom:
                custom_r2_keys.append(key)
            r2_objects.append(
                {
                    "key": key,
                    "backup_rel": backup_rel,
                    "size": len(blob),
                    "sha256": _sha256_bytes(blob),
                    "is_custom": is_custom,
                }
            )
        if failed_r2_keys:
            return {
                "ok": False,
                "reason": "r2_download_failed",
                "backup_dir": str(backup_root),
                "r2_configured": r2_configured,
                "local_files_count": len(local_files),
                "r2_objects_count": len(r2_objects),
                "failed_r2_keys": failed_r2_keys,
                "custom_r2_keys": custom_r2_keys,
                "custom_local_files": custom_local_files,
                "custom_catalog_ids": custom_catalog_ids,
            }

    manifest = {
        "version": 1,
        "created_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prefix": safe_prefix,
        "bucket": client.bucket,
        "r2_configured": r2_configured,
        "data_dir": str(data_root),
        "generated_dir": str(gen_root) if gen_root is not None else "",
        "local_files": local_files,
        "r2_objects": r2_objects,
        "custom_r2_keys": custom_r2_keys,
        "custom_local_files": custom_local_files,
        "custom_catalog_ids": custom_catalog_ids,
    }
    manifest_path = backup_root / BACKUP_MANIFEST_NAME
    _write_bytes_atomic(
        manifest_path,
        json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
    )

    return {
        "ok": True,
        "backup_dir": str(backup_root),
        "manifest_path": str(manifest_path),
        "r2_configured": r2_configured,
        "local_files_count": len(local_files),
        "r2_objects_count": len(r2_objects),
        "custom_r2_keys": custom_r2_keys,
        "custom_local_files": custom_local_files,
        "custom_catalog_ids": custom_catalog_ids,
    }


def verify_backup_snapshot(backup_dir: Path) -> tuple[dict[str, Any], list[str]]:
    """Verify backup manifest shape, safe paths, file sizes, and SHA-256 digests."""
    backup_root = Path(backup_dir).resolve()
    manifest_path = backup_root / BACKUP_MANIFEST_NAME
    if not manifest_path.is_file():
        return {}, [f"Missing {BACKUP_MANIFEST_NAME} in {backup_root}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {}, [f"Failed to parse {BACKUP_MANIFEST_NAME}: {exc}"]

    if not isinstance(manifest, dict):
        return {}, [f"{BACKUP_MANIFEST_NAME} must be a JSON object"]

    errors: list[str] = []
    try:
        validate_safe_prefix(str(manifest.get("prefix") or ""))
    except ValueError as exc:
        errors.append(str(exc))

    for section in ("local_files", "r2_objects"):
        entries = manifest.get(section)
        if not isinstance(entries, list):
            errors.append(f"{section} must be a list")
            continue
        for idx, entry in enumerate(entries):
            if not isinstance(entry, dict):
                errors.append(f"{section}[{idx}] must be an object")
                continue
            backup_rel = str(entry.get("backup_rel") or "")
            try:
                rel_p = _validate_safe_rel_path(backup_rel)
            except ValueError as exc:
                errors.append(f"{section}[{idx}]: {exc}")
                continue
            file_path = (backup_root / rel_p).resolve()
            if not _is_within_root(file_path, backup_root):
                errors.append(f"{section}[{idx}]: backup_rel escapes backup_dir: {backup_rel!r}")
                continue
            if not file_path.is_file():
                errors.append(f"{section}[{idx}]: missing backup file {backup_rel!r}")
                continue
            expected_size = entry.get("size")
            actual_size = file_path.stat().st_size
            if not isinstance(expected_size, int) or isinstance(expected_size, bool) or actual_size != expected_size:
                errors.append(
                    f"{section}[{idx}]: size mismatch for {backup_rel!r} "
                    f"(expected {expected_size!r}, got {actual_size})"
                )
                continue
            expected_sha = str(entry.get("sha256") or "")
            actual_sha = _sha256_file(file_path)
            if not expected_sha or actual_sha != expected_sha:
                errors.append(
                    f"{section}[{idx}]: sha256 mismatch for {backup_rel!r} "
                    f"(expected {expected_sha!r}, got {actual_sha})"
                )

    return manifest, errors


def restore_online_resources(
    client: r2_storage.R2StorageClient,
    *,
    backup_dir: Path,
    data_dir: Optional[Path] = None,
    generated_dir: Optional[Path] = None,
    restore_local: bool = True,
    restore_r2: bool = True,
    purge_current_before_restore: bool = True,
) -> dict[str, Any]:
    """Restore local online data and R2 `exercises/` objects from a verified snapshot."""
    backup_root = Path(backup_dir).resolve()
    manifest, errors = verify_backup_snapshot(backup_root)
    if errors:
        return {
            "ok": False,
            "reason": "invalid_backup",
            "backup_dir": str(backup_root),
            "restored_local_files": 0,
            "restored_r2_objects": 0,
            "removed_partial_r2_keys": 0,
            "failed_r2_keys": [],
            "cleanup_failed_keys": [],
            "errors": errors,
        }

    safe_prefix = validate_safe_prefix(str(manifest.get("prefix") or SAFE_PREFIX))
    target_data_dir = Path(data_dir).resolve() if data_dir is not None else Path(str(manifest.get("data_dir") or "")).resolve()
    raw_gen = str(manifest.get("generated_dir") or "").strip()
    target_gen_dir: Optional[Path]
    if generated_dir is not None:
        target_gen_dir = Path(generated_dir).resolve()
    elif raw_gen:
        target_gen_dir = Path(raw_gen).resolve()
    else:
        target_gen_dir = None

    r2_entries = list(manifest.get("r2_objects") or [])
    r2_configured = bool(client.is_configured())
    r2_skipped = False
    if restore_r2 and (r2_entries or manifest.get("r2_configured")) and not r2_configured:
        if r2_entries:
            return {
                "ok": False,
                "reason": "r2_not_configured",
                "backup_dir": str(backup_root),
                "restored_local_files": 0,
                "restored_r2_objects": 0,
                "removed_partial_r2_keys": 0,
                "failed_r2_keys": [],
                "cleanup_failed_keys": [],
                "errors": ["R2 is not configured but backup contains R2 objects"],
            }
        r2_skipped = True

    restored_local_files = 0
    restore_errors: list[str] = []

    if restore_local:
        if purge_current_before_restore:
            purge_local_online_data(target_data_dir, target_gen_dir)
        for entry in manifest.get("local_files") or []:
            target = str(entry.get("target") or "")
            rel_path = _validate_safe_rel_path(str(entry.get("rel_path") or ""))
            backup_rel = _validate_safe_rel_path(str(entry.get("backup_rel") or ""))
            src_path = (backup_root / backup_rel).resolve()
            if target == "data":
                dst_path = (target_data_dir / rel_path).resolve()
                if not _is_within_root(dst_path, target_data_dir):
                    restore_errors.append(f"Unsafe data destination: {rel_path}")
                    continue
            elif target == "generated_papers":
                if target_gen_dir is None:
                    restore_errors.append(f"No generated_dir configured to restore {rel_path}")
                    continue
                dst_path = (target_gen_dir / rel_path).resolve()
                if not _is_within_root(dst_path, target_gen_dir):
                    restore_errors.append(f"Unsafe generated_papers destination: {rel_path}")
                    continue
            else:
                restore_errors.append(f"Unknown local restore target {target!r} for {rel_path}")
                continue
            _write_bytes_atomic(dst_path, src_path.read_bytes())
            restored_local_files += 1

    restored_r2_objects = 0
    removed_partial_r2_keys = 0
    failed_r2_keys: list[str] = []
    cleanup_failed_keys: list[str] = []

    if restore_r2 and r2_configured:
        backup_key_set: set[str] = set()
        for entry in r2_entries:
            key = str(entry.get("key") or "")
            if not key.startswith(SAFE_PREFIX):
                restore_errors.append(f"Refusing to restore unsafe R2 key: {key!r}")
                failed_r2_keys.append(key)
                continue
            _validate_safe_rel_path(key)
            backup_key_set.add(key)
            backup_rel = _validate_safe_rel_path(str(entry.get("backup_rel") or ""))
            src_path = (backup_root / backup_rel).resolve()
            res = client.upload_bytes(
                key,
                src_path.read_bytes(),
                content_type=_content_type_for_key(key),
            )
            if isinstance(res, dict) and res.get("ok"):
                restored_r2_objects += 1
            else:
                failed_r2_keys.append(key)
                restore_errors.append(f"Failed to upload R2 object {key!r}")

        if not failed_r2_keys and purge_current_before_restore:
            current_keys = [k for k in client.list_objects(prefix=safe_prefix) if k.startswith(SAFE_PREFIX)]
            for key in current_keys:
                if key in backup_key_set:
                    continue
                if client.delete_object(key):
                    removed_partial_r2_keys += 1
                else:
                    cleanup_failed_keys.append(key)
                    restore_errors.append(f"Failed to delete stray R2 object {key!r}")

    ok = not restore_errors and not failed_r2_keys and not cleanup_failed_keys
    result: dict[str, Any] = {
        "ok": ok,
        "backup_dir": str(backup_root),
        "restored_local_files": restored_local_files,
        "restored_r2_objects": restored_r2_objects,
        "removed_partial_r2_keys": removed_partial_r2_keys,
        "failed_r2_keys": failed_r2_keys,
        "cleanup_failed_keys": cleanup_failed_keys,
        "errors": restore_errors,
    }
    if r2_skipped:
        result["r2_skipped"] = True
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely list, back up, restore, or purge online exam resources under exercises/ in Cloudflare R2."
    )
    parser.add_argument(
        "--prefix",
        default=SAFE_PREFIX,
        help="R2 key prefix to target (must start with 'exercises/').",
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
    mode.add_argument(
        "--backup-only",
        action="store_true",
        help="Create a SHA-256 verified backup snapshot of local data and R2 exercises/ without deleting.",
    )
    mode.add_argument(
        "--restore-from",
        default="",
        metavar="PATH",
        help="Restore local online data and R2 exercises/ objects from a verified backup snapshot directory.",
    )
    parser.add_argument(
        "--backup-dir",
        default="",
        help="Target directory for backup snapshot (required for --backup-only; optional pre-purge guard for --apply).",
    )
    parser.add_argument(
        "--keep-extra-on-restore",
        action="store_true",
        help="When restoring with --restore-from, keep stray extra local/R2 files instead of removing them.",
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
    data_dir = Path(args.data_dir)
    gen_dir = Path(args.generated_dir)

    if args.backup_only:
        if not str(args.backup_dir or "").strip():
            print("[purge-r2] ERROR: --backup-dir is required with --backup-only", file=sys.stderr, flush=True)
            return 2
        if not client.is_configured() and not args.allow_unconfigured:
            missing = missing_r2_env_vars()
            print(
                f"[purge-r2] ERROR: R2 is not configured (bucket={client.bucket!r}); "
                f"missing env vars: {', '.join(missing)}. Backup aborted.",
                file=sys.stderr,
                flush=True,
            )
            return 1
        try:
            bres = backup_online_resources(
                client,
                backup_dir=Path(args.backup_dir),
                data_dir=data_dir,
                generated_dir=gen_dir,
                prefix=safe_prefix,
            )
        except ValueError as exc:
            print(f"[purge-r2] ERROR: {exc}", file=sys.stderr, flush=True)
            return 2
        if not bres["ok"]:
            print(
                f"[purge-r2] ERROR: backup failed ({bres.get('reason')}): "
                f"failed_r2={len(bres.get('failed_r2_keys') or [])}",
                file=sys.stderr,
                flush=True,
            )
            return 1
        print(
            f"[purge-r2] backup ok: dir={bres['backup_dir']} "
            f"r2_configured={bres['r2_configured']} "
            f"local_files={bres['local_files_count']} "
            f"r2_objects={bres['r2_objects_count']} "
            f"custom_r2={len(bres['custom_r2_keys'])} "
            f"custom_local={len(bres['custom_local_files'])} "
            f"custom_catalog={len(bres['custom_catalog_ids'])}",
            flush=True,
        )
        return 0

    if str(args.restore_from or "").strip():
        rres = restore_online_resources(
            client,
            backup_dir=Path(args.restore_from),
            data_dir=data_dir,
            generated_dir=gen_dir,
            purge_current_before_restore=not bool(args.keep_extra_on_restore),
        )
        if not rres["ok"]:
            print(
                f"[purge-r2] ERROR: restore failed ({rres.get('reason') or 'error'}): "
                f"errors={rres.get('errors')}",
                file=sys.stderr,
                flush=True,
            )
            return 1
        print(
            f"[purge-r2] restore ok: dir={rres['backup_dir']} "
            f"local_files={rres['restored_local_files']} "
            f"r2_objects={rres['restored_r2_objects']} "
            f"removed_partial_r2={rres['removed_partial_r2_keys']} "
            f"r2_skipped={bool(rres.get('r2_skipped'))}",
            flush=True,
        )
        return 0

    if args.apply and str(args.backup_dir or "").strip():
        if not client.is_configured() and not args.allow_unconfigured:
            missing = missing_r2_env_vars()
            print(
                f"[purge-r2] ERROR: R2 is not configured (bucket={client.bucket!r}); "
                f"missing env vars: {', '.join(missing)}. Refusing to purge without R2 backup.",
                file=sys.stderr,
                flush=True,
            )
            return 1
        try:
            bres = backup_online_resources(
                client,
                backup_dir=Path(args.backup_dir),
                data_dir=data_dir,
                generated_dir=gen_dir,
                prefix=safe_prefix,
            )
        except ValueError as exc:
            print(f"[purge-r2] ERROR: backup validation failed: {exc}. Nothing was deleted.", file=sys.stderr, flush=True)
            return 2
        if not bres["ok"]:
            print(
                f"[purge-r2] ERROR: pre-purge backup failed ({bres.get('reason')}): "
                f"failed_r2={len(bres.get('failed_r2_keys') or [])}. Nothing was deleted.",
                file=sys.stderr,
                flush=True,
            )
            return 1
        print(
            f"[purge-r2] pre-purge backup ok: dir={bres['backup_dir']} "
            f"local_files={bres['local_files_count']} r2_objects={bres['r2_objects_count']} "
            f"custom_r2={len(bres['custom_r2_keys'])} "
            f"custom_local={len(bres['custom_local_files'])} "
            f"custom_catalog={len(bres['custom_catalog_ids'])}",
            flush=True,
        )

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
        elif r2_exit != 0:
            print(
                "[purge-r2] ERROR: skipping local online data purge because R2 purge failed.",
                file=sys.stderr,
                flush=True,
            )
        else:
            local_res = purge_local_online_data(data_dir, gen_dir)
            print(
                f"[purge-r2] local purge done: removed_files={local_res['removed_files']} "
                f"removed_dirs={local_res['removed_dirs']}",
                flush=True,
            )

    return r2_exit


if __name__ == "__main__":
    raise SystemExit(main())
