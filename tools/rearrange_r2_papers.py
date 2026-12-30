#!/usr/bin/env python3
"""Rearrange local and Cloudflare R2 `.zip` exam packs to the canonical Guangdong CELST Part B spec.

Ensures every `.zip` pack (online bank, AI-generated, and local exercise packs) has:
  - No legacy `schemaVersion`
  - Canonical `flow` with:
      partBAskPrepSec=20, partBAskRecordSec=10,
      partBReplyPlayCount=2, partBReplyGapMs=5000,
      partBAnsLeadPauseMs=2700, partBAnsPlayCount=2, partBAnsGapMs=5000,
      partBAnsPrepSec=10, partBAnsRecordSec=10
  - When Part B is present (`full` or `part_b`):
      dialoguePlayCount=1
      threeQuestions[*]: prepareSec=20, recordSec=10, replyPlayCount=2, replyGapMs=5000
      fiveAnswers[*]: prepareSec=10, recordSec=10, questionPlayCount=2, questionGapMs=5000,
                      includesLeadIn=False, lead-in phrase stripped from questionEn

Safety guarantees:
  - Strictly enforces `--prefix` starting with `exercises/` so `releases/` installer
    mirrors and any other bucket prefixes can NEVER be modified.
  - Defaults to `--dry-run`; actual writes/uploads require explicit `--apply`.
  - Every modified ZIP is validated via `tools/validate_pack.validate(...)` before
    replacing local files or re-uploading to R2.
  - Never prints secret values or credentials.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import validate_pack  # noqa: E402

SAFE_PREFIX = "exercises/"
DEFAULT_R2_PUBLIC_HOST = "https://download.opencelst.cv"

CANONICAL_FLOW: dict[str, int] = {
    "partAPrepSec": 60,
    "partAListenAgainCountdownSec": 5,
    "partARecordCountdownSec": 5,
    "partBScenarioReadSec": 30,
    "partBCountdownSec": 3,
    "partBAskPrepSec": 20,
    "partBAskRecordSec": 10,
    "partBReplyPlayCount": 2,
    "partBReplyGapMs": 5000,
    "partBAnsLeadPauseMs": 2700,
    "partBAnsPlayCount": 2,
    "partBAnsGapMs": 5000,
    "partBAnsPrepSec": 10,
    "partBAnsRecordSec": 10,
    "partCSynopsisReadSec": 15,
    "partCInterPlayGapSec": 5,
    "partCPrepSec": 60,
    "partCRetellCountdownSec": 5,
    "partCRecordSec": 120,
}

_ANS_LEAD_IN_RE = re.compile(
    r"^\s*(?:now\s+)?please\s+get\s+ready\s+to\s+answer\s+the\s+"
    r"(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|\d+)\s+"
    r"question[.!?:;,\s-]*",
    re.IGNORECASE,
)


def validate_safe_prefix(prefix: str) -> str:
    cleaned = str(prefix or "").strip().lstrip("/")
    if not cleaned:
        raise ValueError("Refusing empty prefix: must start with 'exercises/'")
    if ".." in cleaned or "\\" in cleaned:
        raise ValueError(f"Refusing unsafe prefix with traversal characters: {cleaned!r}")
    if not cleaned.startswith(SAFE_PREFIX):
        raise ValueError(
            f"Refusing prefix {cleaned!r}: only objects under '{SAFE_PREFIX}' may be modified "
            "(releases/ is strictly protected)."
        )
    return cleaned


def strip_question_lead_in(text: Any) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    cleaned = _ANS_LEAD_IN_RE.sub("", raw).strip()
    return cleaned if cleaned else raw


def normalize_manifest_for_celst(manifest: dict[str, Any]) -> bool:
    """Mutate manifest dict in-place to conform to standard CELST Part B spec.

    Returns True if any field changed.
    """
    before = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    manifest.pop("schemaVersion", None)

    existing_flow = manifest.get("flow") if isinstance(manifest.get("flow"), dict) else {}
    merged_flow = {**CANONICAL_FLOW, **existing_flow}
    merged_flow["partBAskPrepSec"] = 20
    merged_flow["partBAskRecordSec"] = 10
    merged_flow["partBReplyPlayCount"] = 2
    merged_flow["partBReplyGapMs"] = 5000
    merged_flow["partBAnsLeadPauseMs"] = 2700
    merged_flow["partBAnsPlayCount"] = 2
    merged_flow["partBAnsGapMs"] = 5000
    merged_flow["partBAnsPrepSec"] = 10
    merged_flow["partBAnsRecordSec"] = 10
    manifest["flow"] = merged_flow

    section = str(manifest.get("section") or "full").strip().lower()
    pb = manifest.get("partB")
    if isinstance(pb, dict) and (
        section in ("full", "part_b")
        or bool(pb.get("threeQuestions"))
        or bool(pb.get("fiveAnswers"))
    ):
        pb["dialoguePlayCount"] = 1
        three_qs = pb.get("threeQuestions")
        if isinstance(three_qs, list):
            for q in three_qs:
                if not isinstance(q, dict):
                    continue
                q["prepareSec"] = 20
                q["recordSec"] = 10
                q["replyPlayCount"] = 2
                q["replyGapMs"] = 5000
        five_as = pb.get("fiveAnswers")
        if isinstance(five_as, list):
            for q in five_as:
                if not isinstance(q, dict):
                    continue
                q["prepareSec"] = 10
                q["recordSec"] = 10
                q["questionPlayCount"] = 2
                q["questionGapMs"] = 5000
                q["includesLeadIn"] = False
                if "questionEn" in q:
                    q["questionEn"] = strip_question_lead_in(q.get("questionEn"))

    after = json.dumps(manifest, ensure_ascii=False, sort_keys=True)
    return after != before


def rearrange_zip_bytes(zip_bytes: bytes) -> tuple[bytes, bool, list[str]]:
    """Rearrange `manifest.json` inside a `.zip` archive while keeping all media byte-for-byte.

    Returns `(new_zip_bytes, changed, errors)`.
    """
    try:
        zin = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except zipfile.BadZipFile as exc:
        return zip_bytes, False, [f"bad zip: {exc}"]

    with zin:
        if "manifest.json" not in zin.namelist():
            return zip_bytes, False, ["missing manifest.json"]
        try:
            manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return zip_bytes, False, [f"invalid manifest.json: {exc}"]
        if not isinstance(manifest, dict):
            return zip_bytes, False, ["manifest.json root is not a JSON object"]

        changed = normalize_manifest_for_celst(manifest)
        if not changed:
            return zip_bytes, False, []

        out_buf = io.BytesIO()
        new_manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        with zipfile.ZipFile(out_buf, "w") as zout:
            for info in zin.infolist():
                if info.filename == "manifest.json":
                    new_info = zipfile.ZipInfo("manifest.json", date_time=info.date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    zout.writestr(new_info, new_manifest_bytes)
                else:
                    raw = zin.read(info.filename)
                    clone_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    clone_info.compress_type = info.compress_type
                    clone_info.external_attr = info.external_attr
                    zout.writestr(clone_info, raw)
        new_bytes = out_buf.getvalue()

    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
        tmp_path = Path(tf.name)
        tf.write(new_bytes)
    try:
        errs = validate_pack.validate(str(tmp_path))
    finally:
        tmp_path.unlink(missing_ok=True)
    if errs:
        return zip_bytes, False, list(errs)
    return new_bytes, True, []


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    try:
        os.chmod(tmp, 0o644)
    except OSError:
        pass
    os.replace(tmp, path)


def _update_json_sizes(json_path: Path, filename_to_size: dict[str, int]) -> bool:
    if not json_path.is_file() or not filename_to_size:
        return False
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else None)
    if not isinstance(items, list):
        return False
    dirty = False
    for it in items:
        if not isinstance(it, dict):
            continue
        fn = str(it.get("filename") or f"{it.get('id')}.zip").strip()
        new_size = filename_to_size.get(fn)
        if new_size is not None and int(it.get("sizeBytes") or it.get("size_bytes") or 0) != new_size:
            if "sizeBytes" in it or "size_bytes" not in it:
                it["sizeBytes"] = new_size
            else:
                it["size_bytes"] = new_size
            dirty = True
    if dirty:
        _write_bytes_atomic(json_path, json.dumps(raw, ensure_ascii=False, indent=2).encode("utf-8"))
    return dirty


def rearrange_local_zips(
    data_dir: Path,
    generated_dir: Optional[Path] = None,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    data_root = Path(data_dir)
    zip_files: list[Path] = []
    for sub in (
        data_root / "online_bank" / "full",
        data_root / "online_bank" / "part_a",
        data_root / "online_bank" / "part_b",
        data_root / "online_bank" / "part_c",
        data_root / "exercises",
        data_root / "online_feed",
    ):
        if sub.is_dir():
            zip_files.extend(sorted(p for p in sub.rglob("*.zip") if p.is_file()))
    if generated_dir is not None and Path(generated_dir).is_dir():
        zip_files.extend(sorted(p for p in Path(generated_dir).glob("*.zip") if p.is_file()))

    checked = 0
    changed = 0
    updated_sizes: dict[str, int] = {}
    errors: list[str] = []

    for zp in zip_files:
        checked += 1
        raw = zp.read_bytes()
        new_bytes, is_changed, errs = rearrange_zip_bytes(raw)
        if errs:
            errors.append(f"local:{zp}: {errs}")
            continue
        if not is_changed:
            continue
        changed += 1
        if apply:
            _write_bytes_atomic(zp, new_bytes)
            updated_sizes[zp.name] = len(new_bytes)

    if apply and updated_sizes:
        _update_json_sizes(data_root / "exercise_catalog.json", updated_sizes)
        _update_json_sizes(data_root / "online_bank" / "manifest.json", updated_sizes)

    return {
        "ok": not errors,
        "checked": checked,
        "changed": changed,
        "updated_sizes": updated_sizes,
        "errors": errors,
    }


def purge_cf_urls(
    urls: list[str],
    *,
    cf_api_token: str,
    cf_zone_id: str,
    batch_size: int = 30,
    timeout: float = 15.0,
) -> dict[str, Any]:
    tok = (cf_api_token or "").strip()
    zone = (cf_zone_id or "").strip()
    clean_urls = list(dict.fromkeys(u.strip() for u in urls if u.strip().startswith("https://")))
    if not tok or not zone or not clean_urls:
        return {"ok": True, "skipped": True, "purged": 0}
    purged = 0
    errors: list[str] = []
    endpoint = f"https://api.cloudflare.com/client/v4/zones/{zone}/purge_cache"
    step = max(1, min(30, int(batch_size)))
    for i in range(0, len(clean_urls), step):
        batch = clean_urls[i : i + step]
        req = urllib.request.Request(
            endpoint,
            data=json.dumps({"files": batch}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if resp.status == 200 and body.get("success") is True:
                    purged += len(batch)
                else:
                    errors.append(f"batch {i // step + 1}: status={resp.status}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            errors.append(f"batch {i // step + 1}: {type(exc).__name__}")
    return {"ok": not errors, "skipped": False, "purged": purged, "errors": errors}


def rearrange_r2_prefix(
    client: Any,
    *,
    prefix: str = SAFE_PREFIX,
    apply: bool = False,
    data_dir: Optional[Path] = None,
) -> dict[str, Any]:
    safe_prefix = validate_safe_prefix(prefix)
    if not client.is_configured():
        return {
            "ok": False,
            "reason": "not_configured",
            "prefix": safe_prefix,
            "checked": 0,
            "changed": 0,
            "uploaded": 0,
            "updated_keys": [],
            "updated_sizes": {},
            "errors": [],
        }

    keys = [k for k in client.list_objects(prefix=safe_prefix) if k.startswith(safe_prefix) and k.endswith(".zip")]
    checked = 0
    changed = 0
    uploaded = 0
    updated_keys: list[str] = []
    updated_sizes: dict[str, int] = {}
    errors: list[str] = []

    for key in sorted(keys):
        checked += 1
        data = client.download_bytes(key)
        if not data:
            errors.append(f"r2:{key}: download failed")
            continue
        new_bytes, is_changed, errs = rearrange_zip_bytes(data)
        if errs:
            errors.append(f"r2:{key}: {errs}")
            continue
        if not is_changed:
            continue
        changed += 1
        updated_keys.append(key)
        if apply:
            res = client.upload_bytes(key, new_bytes, content_type="application/zip")
            if res.get("ok"):
                uploaded += 1
                updated_sizes[Path(key).name] = len(new_bytes)
            else:
                errors.append(f"r2:{key}: upload failed ({res.get('status') or res.get('error') or res.get('reason')})")

    if apply and updated_sizes and data_dir is not None:
        _update_json_sizes(Path(data_dir) / "exercise_catalog.json", updated_sizes)

    return {
        "ok": not errors,
        "prefix": safe_prefix,
        "checked": checked,
        "changed": changed,
        "uploaded": uploaded,
        "updated_keys": updated_keys,
        "updated_sizes": updated_sizes,
        "errors": errors,
    }


def _resolve_cf_credentials() -> tuple[str, str]:
    tok = (os.environ.get("CF_API_TOKEN") or os.environ.get("CI_CF_API_TOKEN") or "").strip()
    zone = (os.environ.get("CF_ZONE_ID") or os.environ.get("CI_CF_ZONE_ID") or "").strip()
    return tok, zone


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Rearrange local and R2 exercise ZIP packs to canonical CELST Part B spec.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Inspect and report changes without modifying files (default).")
    mode.add_argument("--apply", action="store_true", help="Rewrite local ZIPs and re-upload modified ZIPs to R2.")
    p.add_argument("--local-only", action="store_true", help="Process only local ZIP directories without touching R2.")
    p.add_argument("--prefix", default=SAFE_PREFIX, help="R2 prefix to rearrange (must start with 'exercises/').")
    p.add_argument("--data-dir", default=str(REPO_ROOT / "server" / "data"), help="Server data directory.")
    p.add_argument("--generated-dir", default=str(REPO_ROOT / "server" / "generated_papers"), help="Generated papers directory.")
    p.add_argument("--purge-cf", action="store_true", help="Purge Cloudflare cache for updated R2 ZIP URLs.")
    p.add_argument("--allow-unconfigured", action="store_true", help="Exit 0 when R2 credentials are absent.")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    try:
        from server import secret_vault

        secret_vault.load_runtime_env()
    except Exception:
        pass

    args = build_parser().parse_args(argv)
    try:
        safe_prefix = validate_safe_prefix(args.prefix)
    except ValueError as exc:
        print(f"[rearrange-r2] ERROR: {exc}", file=sys.stderr, flush=True)
        return 2

    apply_changes = bool(args.apply)
    mode_label = "apply" if apply_changes else "dry-run"
    local_res = rearrange_local_zips(
        Path(args.data_dir),
        Path(args.generated_dir),
        apply=apply_changes,
    )
    print(
        f"[rearrange-local] mode={mode_label} checked={local_res['checked']} "
        f"changed={local_res['changed']} errors={len(local_res['errors'])}",
        flush=True,
    )
    for err in local_res["errors"]:
        print(f"  - {err}", file=sys.stderr, flush=True)

    exit_code = 0 if local_res["ok"] else 1
    if args.local_only:
        return exit_code

    from server import r2_storage

    r2_client = r2_storage.get_r2_client()
    r2_res = rearrange_r2_prefix(
        r2_client,
        prefix=safe_prefix,
        apply=apply_changes,
        data_dir=Path(args.data_dir),
    )
    if r2_res.get("reason") == "not_configured":
        print("[rearrange-r2] R2 is not configured; skipped R2 pass.", flush=True)
        if not args.allow_unconfigured:
            exit_code = 1
        return exit_code

    print(
        f"[rearrange-r2] mode={mode_label} prefix={safe_prefix} checked={r2_res['checked']} "
        f"changed={r2_res['changed']} uploaded={r2_res['uploaded']} errors={len(r2_res['errors'])}",
        flush=True,
    )
    for err in r2_res["errors"]:
        print(f"  - {err}", file=sys.stderr, flush=True)
    if not r2_res["ok"]:
        exit_code = 1

    if apply_changes and args.purge_cf and r2_res["updated_keys"]:
        base_url = (r2_client.public_base_url or DEFAULT_R2_PUBLIC_HOST).rstrip("/")
        urls = [f"{base_url}/{k.lstrip('/')}" for k in r2_res["updated_keys"]]
        cf_tok, cf_zone = _resolve_cf_credentials()
        cf_res = purge_cf_urls(urls, cf_api_token=cf_tok, cf_zone_id=cf_zone)
        print(
            f"[rearrange-cf] skipped={cf_res.get('skipped')} purged={cf_res.get('purged')} "
            f"errors={len(cf_res.get('errors') or [])}",
            flush=True,
        )
        for err in cf_res.get("errors") or []:
            print(f"  - {err}", file=sys.stderr, flush=True)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
